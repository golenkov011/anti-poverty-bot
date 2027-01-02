# G130 — integrated release-readiness evidence ledger

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DOCUMENTATION ONLY / IMPLEMENTATION AND RELEASE GATES OPEN  
**Целевой срок:** 2027-01-02  
**Основание:** G54, G97–G129; approved D-03 model C; approved A2+B3.

## 1. Назначение

G130 сводит в единый реестр доказательства, необходимые для коммерческого релиза «Мой Финансовый Помощник». Реестр связывает:
- девять source work packages WP-PAY/WP-GEN/WP-PROD/WP-CONSENT/WP-LIFE/WP-AI/WP-REM/WP-FSM/WP-READY;
- инвентарь G54: 140 caller rows и 156 direct calls;
- миграционные фазы M0–M11 из G127 и safety/acceptance наборы G128–G129;
- owner/legal решения, source approval, тестовые доказательства и release gates.

Документ не является доказательством выполнения работ. Он не меняет исходники, схему, БД, настройки провайдеров или production.

## 2. Правила статусов и доказательств

Каждый результат должен иметь один из следующих статусов:

| Статус | Значение |
|---|---|
| DOCUMENTED | описан в документации; не означает реализацию |
| SOURCE-APPROVED | владелец отдельно разрешил конкретный source patch |
| SOURCE-IMPLEMENTED | код изменён и прочитан обратно из целевой ветки |
| STATIC-REVIEWED | выполнена проверка исходного текста; runtime не проверен |
| TEST-PASSED | тест фактически выполнен в разрешённой изолированной среде; приложен результат |
| SCHEMA-APPLIED | конкретная миграция применена к указанной БД и подтверждена read-only evidence |
| RELEASE-VERIFIED | production acceptance checks фактически пройдены в разрешённом релизном окне |

Запрещено повышать статус по предположению. Документ, Protocol, fake или тест-кейс не равны рабочему adapter, runtime wiring или успешному тесту. Commit SHA подтверждает изменение Git-файла, но не поведение приложения.

Минимальная запись доказательства: идентификатор требования; branch/commit; файл и blob SHA либо migration ID/checksum; команда/среда; дата; результат; reviewer; известные ограничения.

## 3. Сводка текущей доказательной позиции

| Область | Что подтверждено | Чего это НЕ подтверждает | Текущий статус |
|---|---|---|---|
| Архитектурные Protocols | Pure contracts и DTO присутствуют в перечисленных G127 модулях; readiness_contracts.py и application_ports.py созданы по отдельному разрешению | Нет доказательства concrete SQLite/PostgreSQL adapters и runtime wiring | DOCUMENTED / STATIC-REVIEWED |
| Caller inventory | G54 описывает 140 строк caller inventory и 156 direct calls | Нет доказательства, что все caller rows уже мигрированы или закрыты | DOCUMENTED |
| Payments | В текущей ветке описаны checkout, chain, refund/cancel/recovery safeguards и operator reconciliation flows | Нет runtime-тестов в этом цикле, schema migration или production verification | DOCUMENTED / STATIC-REVIEWED |
| Generation/product | Есть модели и Protocols, карта WP-GEN/WP-PROD и acceptance design | Нет generation-aware persistence adapter/caller cutover | DOCUMENTED |
| Consent/lifecycle | D-03 model C и A2+B3 приняты; G110–G113 описывают implementation/legal gates | Нет B3 event store, A2 archive migration, lifecycle saga или approved retention periods | DECISION-APPROVED / DOCUMENTED |
| AI | Описаны request lifecycle, global spend accounting, quota split и consent requirements | Нет подтверждённого provider accounting/runtime enforcement/cost reconciliation | DOCUMENTED |
| Reminders/FSM | Описаны durable occurrence/lease/fence и state-carrier requirements | Нет доказательства durable queue adapters и crash/restart semantics in runtime | DOCUMENTED |
| Readiness | Pure readiness contract создан | Нет schema version adapter, migration receipt или startup fail-closed wiring | DOCUMENTED |
| Migration safety | G128 PRE-01..10 and G129 acceptance/failure cases описаны | Не выполнены DB inventory, backup/restore, DDL, migration или tests | DOCUMENTED |
| Production | Production не изменялась в рамках этого пакета | Нельзя заявлять готовность бота или коммерческий запуск | NOT VERIFIED |

## 4. Work-package evidence ledger

| WP | Scope and closure evidence | Blocking dependencies | Status |
|---|---|---|---|
| WP-PAY | PaymentContext boundary; atomic checkout/chain isolation; duplicate/orphan/delayed events; refund/cancel UNKNOWN recovery; exact charge reconciliation; SQLite/PostgreSQL parity | D-02 and payment/legal decisions; source approval; schema package S-PAY; isolated test permission | DESIGN ONLY |
| WP-GEN | Exact generation lifecycle; lock/version/operation identity; stale-context rejection; concurrent open/close; immutable UserDataContext | G34, D-01; S-GEN; source approval | DESIGN ONLY |
| WP-PROD | Generation-owned diagnostic/progress/snapshot/plan/task/report/history; atomic finalization; owner keys; G54 PRODUCT caller closure | D-07/D-08; A2; S-PROD; source approval | DESIGN ONLY |
| WP-CONSENT | B3 append-only events/projection; exact policy version; D-03 shared lifecycle fence; revoke/read race evidence | D-03 approved; retention/legal signoff O-113; S-B3; source approval | DECISION + DESIGN |
| WP-LIFE | Versioned close/delete saga; checkpoints; idempotency; A2 exclusion; minimal deletion receipt; backup handling | G34; O-113; D-01/D-02 and lifecycle decisions; source/schema approval | DESIGN ONLY |
| WP-AI | Separate provider spend, user quota, request lifecycle, provider call and answer delivery; budget/race/timeout/revoke tests | D-05; D-02; provider/cost choice; S-AI; AI consent and source approval | DESIGN ONLY |
| WP-REM | Durable reminder occurrence, lease/fencing, fresh subscription+generation+consent authorization, delivery receipt, UNKNOWN handling | G34; D-07/D-08; S-REM; source approval | DESIGN ONLY |
| WP-FSM | Stable operation/context across wizard steps; restart policy; stale callback rejection; duplicate update safety | D-08 and relevant G34 decisions; source approval | DESIGN ONLY |
| WP-READY | Read-only schema/readiness adapter; migration receipt/checksum; fail-closed startup gate; bounded operational diagnostics | G34 and readiness decision; S-READY; source approval | DESIGN ONLY |

A work package is closed only when its required source, schema, tests, migration and runtime evidence all exist. A documentation row cannot close a caller row.

## 5. G54 caller closure protocol

G54 inventory contains 140 caller rows and 156 direct calls. The authoritative row-level inventory remains the G54 artifact; this document does not reproduce or fabricate row identifiers.

For every G54 row, record:
1. exact caller ID and source file/function;
2. current direct call(s) and storage/API target;
3. target application use case and repository port;
4. owner context: PaymentContext, UserDataContext/generation, consent evidence, or explicitly unowned operational context;
5. transaction/UoW boundary and side-effect authorization;
6. source patch commit and readback blob SHA;
7. unit/contract/integration test identifiers and actual results;
8. SQLite/PostgreSQL parity evidence where applicable;
9. disposition: migrated, intentionally retained with rationale, removed by approved change, or blocked;
10. reviewer and closure date.

Allowed dispositions:
- OPEN — not yet evaluated or implemented;
- MAPPED — destination contract identified, implementation absent;
- IMPLEMENTED — source call migrated, tests still pending;
- VERIFIED — all required tests and parity evidence passed;
- EXEMPT — explicit owner-approved rationale and bounded scope;
- BLOCKED — named unresolved decision or dependency.

No row may be marked VERIFIED solely because a new Protocol exists. The G12-003 PRODUCT get_financial_snapshots and G12-004 CONSENT_EVIDENCE has_privacy_consent callsites previously identified in G108 remain open until exact caller closure evidence is added.

## 6. Migration evidence ledger

| Phase | Scope | Required evidence before exit | Current state |
|---|---|---|---|
| M0 | Decision freeze | G34; required D decisions; O-113 legal/owner signoff; payment/provider/tariff choices | OPEN |
| M1 | Schema/caller inventory freeze | Reconciled 26-table source inventory; dynamic delete sets; 140 caller rows/156 calls; approved ownership/FK/index map | DOCUMENTED; live DB not inspected |
| M2 | Additive foundation | Approved migration ID/checksum; schema version and lifecycle/operation/consent foundations; pre/post counts; replay evidence | NOT STARTED |
| M3 | Safe data classification | A2 archive controls; legacy product/consent/AI disposition; no heuristic generation assignment; checksums/counts | NOT STARTED |
| M4 | Adapter parity | Concrete SQLite/PostgreSQL adapters; contract suite; concurrency/rollback parity; isolated DB evidence | NOT STARTED |
| M5 | Payment vertical slice | Payment adapter/callers; exact chain and reconciliation invariants; failure injection; parity tests | NOT STARTED |
| M6 | Consent/lifecycle | B3 events/projection; D-03 fence; close/revoke saga; A2 exclusions; legal retention evidence | NOT STARTED |
| M7 | Product vertical slice | Generation-owned diagnostic/progress/finalize/history/plans/tasks/reports; G54 closure | NOT STARTED |
| M8 | AI/reminders | Provider accounting/request split; durable reminder lifecycle; authorization/delivery tests | NOT STARTED |
| M9 | FSM recovery | Context and operation identity across restart; stale/duplicate callback tests | NOT STARTED |
| M10 | Full verification | G129 matrix; SQLite/Postgres parity; failure injection; security/privacy/payment acceptance | NOT STARTED |
| M11 | Controlled release | Backup/restore; migration receipts; production cutover plan; monitoring/rollback or forward recovery; owner signoff | NOT STARTED |

### 6.1 G128/G129 evidence requirements

G128 PRE-01..PRE-10 are hard preflight stops. No migration starts if any required approval, exact environment identity, source inventory, restorable backup, DDL parity, ownership classification, legal decision, immutable migration artifact, write-quiescence/online protocol, or accountable stop authority is missing.

G129 MIG-PRE-01..10, M2-01..10, M3-01..12, M4-01..12, M5-01..12 and REC-01..08 are planned acceptance/failure cases. They are test specifications, not executed results. Each executed case must retain environment identity, fixture version, test output and resulting database evidence without secrets.

## 7. Decision and approval ledger

### 7.1 Confirmed decisions

| Decision | Approved position | Boundary |
|---|---|---|
| D-03 | Model C: user/account-scoped consent evidence; generation-scoped operation authorization; exact policy version; shared lifecycle fence; composed consent+generation+snapshot read; no new authorizations after revoke commit | Architecture decision only; no source/schema/test/DB approval |
| A2 | Legacy snapshots without generation_id isolated from new history; no heuristic generation assignment; later purge/anonymization only under separately approved retention schedule | No archive or deletion execution approval |
| B3 | Minimal append-only consent events and separate minimal deletion receipt; no financial answers/chat content in events | No retention duration or schema implementation approval |

### 7.2 Pending decisions

- G34 lifecycle states, procedure graph, transitions and authorization boundaries.
- D-01–D-02 and D-04–D-10; no inferred approvals.
- O-113-01 through O-113-10: all owner/legal signoffs remain pending.
- Exact legal basis, operator roles/jurisdiction, user notice, retention triggers/durations, backup treatment and deletion exceptions.
- Payment provider/product/legal terms, tariff and price approval.
- AI provider, per-user/global budgets and cost ceilings.
- Any additional source patch, DDL, database inspection/write, test run, Actions, deployment or production change.

### 7.3 Source permissions

The only source-file creation approvals recorded here are readiness_contracts.py and application_ports.py. No other source modules, adapters, migrations, tests or runtime wiring are authorized by «Продолжай» or by this document. The working branch and existing PR topology remain unchanged.

## 8. Commercial release gates

The target date 2027-01-02 is a planning deadline, not permission to bypass gates.

| Gate | Required exit condition | Current state |
|---|---|---|
| GATE-01 Product scope | All agreed user-facing functionality and acceptance criteria mapped; no feature silently removed/deferred | MAPPED; full implementation not proven |
| GATE-02 Payment safety | Exact Telegram Stars lifecycle and reconciliation tests pass; no ambiguous entitlement/duplicate charge chain | DESIGN ONLY |
| GATE-03 Data/privacy | D-03, A2/B3 implemented; legal basis/notices/retention/deletion approved; revoke/delete race tests pass | PARTIAL DECISIONS; BLOCKED |
| GATE-04 Persistence | SQLite/PostgreSQL adapters and transaction boundaries implemented; parity suite passes | NOT STARTED |
| GATE-05 AI economics/safety | Explicit AI consent; global provider spend ceiling; per-user quota; timeout/recovery and cost evidence | DESIGN ONLY |
| GATE-06 Reliability | Reminder/FSM restart, duplicate, lease and UNKNOWN recovery tests pass | DESIGN ONLY |
| GATE-07 Migration | PRE-01..10 and applicable migration/failure cases pass; backup restore proven | NOT STARTED |
| GATE-08 Security | Secret handling, access boundaries, admin controls, data minimization and operational logging reviewed | NOT VERIFIED |
| GATE-09 Production acceptance | Approved cutover, monitoring, rollback/forward recovery, smoke tests and owner signoff | NOT STARTED |
| GATE-10 Commercial readiness | Approved prices/terms/support process; first-payment/refund/cancel customer journey verified | NOT STARTED |

**Release rule:** any BLOCKED or NOT VERIFIED critical gate means no claim of commercial readiness and no acceptance of real customer payments.

## 9. Execution priority and critical path

1. Close owner/legal decision blockers (G34, required D decisions, O-113) without changing source.
2. Obtain explicit source/schema/test permissions for a bounded vertical slice.
3. Preserve payment-first priority: WP-PAY and its schema/acceptance work must be implemented and verified without attaching generation_id to payment records.
4. Implement required foundation and consent/lifecycle prerequisites in dependency order; do not bypass A2/B3 or D-03.
5. Complete product, AI, reminder and FSM slices with caller-by-caller closure.
6. Run permitted isolated tests and migrations only after explicit approvals and G128 preflight.
7. Perform controlled release only after all critical gates are VERIFIED.

Parallel work is appropriate only where there is no shared schema, source file, owner decision or transaction dependency. No concurrent branch changes are made by this document.

## 10. Current permission and execution boundary

This G130 activity is documentation-only on branch `integration/final-diagnostic-polling-postgres-2026-12-21`. It does not:
- edit source modules or tests;
- create or alter DDL, migration scripts or database objects;
- inspect or modify Neon/Infrlo databases or production environment;
- run tests, compile, GitHub Actions, Telegram API calls or bot processes;
- merge/retarget/close PRs or alter Draft status;
- change billing, provider plans, tariffs or repository visibility.

Existing restrictions remain in force. A separate, explicit approval is required for each gated activity; approval must identify the target file/environment/action. «Продолжай» authorizes continuation of safe documentation/static analysis only.

## 11. Next artifact

G131 should convert the payment-first WP-PAY slice into a file-by-file, function-by-function implementation and acceptance packet, with exact current source references, dependencies, proposed patch boundaries and the approvals needed before any source/schema/test execution. It must remain documentation-only until the owner grants the corresponding permissions.
