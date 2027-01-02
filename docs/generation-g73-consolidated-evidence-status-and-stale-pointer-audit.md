# G73 — сводный статус доказательств и аудит устаревших указателей

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический аудит документов и GitHub readback; не является подтверждением готовности к релизу.

## 1. Цель и источники

G73 сверяет релизные критерии G28 и средовой gate G70 с фактическим состоянием документов после G71/G72. Цель — не допустить, чтобы наличие проектного документа, интерфейса или тестовой функции было ошибочно принято за выполненную интеграцию либо пройденный тест.

Проверены через GitHub readback:
- G28 docs/generation-g28-release-evidence-checklist.md, blob 0085be6282b2f27b881a8168c049896d34b01df0;
- G70 docs/generation-g70-adapter-environment-release-gate.md, blob 24faa9eb14fb9ce2ca4587f145a8884f5e962b53;
- G71 docs/generation-g71-owner-decision-packet-d01-d10.md, blob 2be35c56710503edc5255b60b317dd9dcc66fd11;
- G72 docs/generation-g72-post-approval-execution-sequence.md, blob 36b9618031dedbd837a1c4db0f7aac1885f0d4a3.

Источники отражают состояние рабочей ветки на момент аудита. Никаких тестов, подключений или runtime-действий не выполнялось.

## 2. Нормализация уровней доказательств

Используются уровни G28 без повышения статуса по косвенным признакам:
- DESIGN — существует проект/контракт;
- STATIC — исходник, манифест или документ прочитан и сопоставлен;
- SYNTHETIC — имеются тесты на fake/synthetic fixtures, но они не запускались;
- ISOLATED_DB — фактически выполнены тесты на disposable SQLite/разрешённой тестовой PostgreSQL;
- INTEGRATION — фактически проверен полный handler/worker/provider flow в изолированной среде;
- OWNER_APPROVED — есть явное решение владельца;
- RELEASE_VERIFIED — evidence review и финальное принятие для релиза.

Наличие тестового файла означает только наличие тестового кода. Нельзя маркировать SYNTHETIC как пройденный тест. Уровни ISOLATED_DB, INTEGRATION, OWNER_APPROVED и RELEASE_VERIFIED сейчас не подтверждены этим аудитом.

## 3. Сводный gate register

| Gate | Имеющиеся материалы | Максимальный подтверждённый уровень | Что ещё обязательно |
|---|---|---|---|
| Domain state machines | G0 models, fake tests, G34 proposal | DESIGN + STATIC; SYNTHETIC source exists, not run | G34 approval, execution of unit/transition/fingerprint tests |
| Generation repository contracts | G1 protocol, G60 product protocols, G67 consistency review | DESIGN + STATIC; fake contract tests exist, not run | Concrete SQLite/PG adapters, parity and transaction tests |
| Lifecycle journal and recovery | G5, G29–G35, G41–G44 | DESIGN + STATIC | G34 approval, persistent adapters, crash/recovery and lease-fencing tests |
| External operation journal | G15–G17, G35 | DESIGN + STATIC; fake harness exists, not run | Durable SQLite/PG implementation, atomic audit/outbox, UNKNOWN reconciliation |
| Schema inventory and ownership | G25, G48–G54, G49 manifest | STATIC provisional | Owner-approved ownership/key map, live disposable catalog comparison, FK/index parity |
| PK nullability parity | G49/G50 | STATIC risk inventory (22 candidate columns) | Final key design, data profile, remediation, cross-backend tests |
| SQLite adapter | G68 | DESIGN | Source implementation, isolated disposable tests, no-create and rollback proof |
| PostgreSQL adapter | G69 | DESIGN | Source implementation, authorized isolated DB, mutex/locking/race proof |
| Adapter environment safety | G70 | DESIGN + STATIC checklist | Exact D-08 identity/permission and full pre-test proof package |
| Product generation isolation | G19, G54–G60, G65–G69 | STATIC maps + DESIGN protocols | Runtime context propagation through all callers, repositories and FSM/worker paths |
| Diagnostic finalization idempotency | G62–G65, pure fake | DESIGN + STATIC; SYNTHETIC tests exist, not run | Durable receipt implementation, HMAC/key custody, crash/retry tests |
| Consent evidence | G33, G41, G52, G71 | DESIGN | D-02/D-03, immutable event ledger, generation fence and tests |
| Deletion ledger and restore replay | G5, G8, G34, G50–G52, G71–G72 | DESIGN | D-01/D-02/D-09, independent provider, receipt and restore replay proof |
| Reminder lifecycle | G18, G66–G70, G71–G72 | DESIGN + STATIC | D-06, durable queue/worker, generation/consent fence, UNKNOWN-send tests |
| AI lifecycle/accounting | G37–G45, G41–G44, G71–G72 | DESIGN + STATIC | D-02/D-03/D-05/D-09/D-10, global accounting, provider correlation, final delivery fence and tests |
| Payment boundary | existing payment implementation and G52/G71/G72 audits | STATIC | D-04/D-09/D-10, payment evidence/entitlement parity and authorized regression |
| Backup/restore | G8, G28, G34, G70–G72 | DESIGN | D-01/D-02/D-09 and actual isolated restore + tombstone replay |
| Legal/commercial | business plan and G52/G71 | DESIGN | D-10 professional review, approved operator model, terms/privacy/refund/tax evidence |
| Operations and release | G28/G70/G72 | DESIGN + STATIC | monitoring/alerts/runbooks, rollback rehearsal, full evidence review and owner Go |

## 4. Owner decision status

G71 records all D decisions as OPEN:
- D-01 deletion ledger provider/region/failure domain;
- D-02 HMAC/integrity key custody and recovery;
- D-03 consent evidence lifecycle;
- D-04 payment retention and checkout;
- D-05 AI in-flight/cost/timeout policy;
- D-06 reminder unknown-send/revoke policy;
- D-07 legacy mapping/quarantine;
- D-08 exact test DB identity and permission;
- D-09 backup/restore and deletion replay;
- D-10 legal/tax/consumer/operator review.

G34 remains a separate mandatory approval. G71 is a decision packet, not an approval record. G72 is an execution sequence, not permission to start any stage.

## 5. Stale pointer audit

Historical documents are retained as point-in-time records; this audit does not rewrite their original next-step sections.

| Historical pointer | Current status | Treatment |
|---|---|---|
| G28 says next is G29 adapter implementation slice | G29–G72 have since been authored; adapters remain design-only | Historical pointer is superseded by later stage records; do not interpret as adapter implementation completed |
| G70 says next is G71 owner decision packet | G71 has been created and readback-verified | Pointer satisfied; G71 still requires owner review |
| G71 says next work is continued static contract/gap review | G72 and G73 extend that static review | Current work can continue within existing permissions |
| G72 P0 says G34 approval precedes generation lifecycle adapters | G34 still OPEN | Hard blocker remains; no draft-registry implementation |

## 6. Non-negotiable release blockers

The project remains NO-GO for production/commercial activation until all applicable gates are actually verified:
1. G34 and relevant D decisions explicitly approved.
2. Concrete SQLite and PostgreSQL adapters implemented and parity-tested.
3. All 22 candidate PK nullability risks resolved against the final key design.
4. Every PRODUCT read/write/delete/query/worker path carries immutable generation context.
5. Consent revoke/account delete serialized with product writes, AI requests and reminders.
6. Deletion ledger receipts and restore replay proven before workers start.
7. Payment entitlement, refund, recurring-chain and cancellation evidence reconciled.
8. AI spend reservations, provider UNKNOWN states and final delivery fence verified.
9. Reminder duplicate/unknown-send/revoke races verified.
10. Backup/restore, operational recovery, monitoring and rollback rehearsed.
11. Legal, tax, consumer and operator/data-controller review completed.
12. All mandatory tests executed successfully in authorized isolated environments.
13. Owner has explicitly signed final Go/No-Go.

## 7. Current environment and permission status

- No database connection/read, DDL/DML, migration or source-data profiling was performed.
- No tests or Python compile checks were run.
- No GitHub Actions were started.
- No Neon, Infrlo, production, Telegram, AI provider, payment API or deployment was changed.
- No secrets were fetched or displayed.
- No PR merge, retarget, close or Draft-state change occurred.
- The previous restriction on Actions before 2027-01-01 remains in force absent separate permission.
- The existing prohibition on runtime tests before 2027-01-01 remains in force absent separate permission.
- Old Infrlo SQLite data remains out of scope for migration.

## 8. Next safe work

Continue static review only: reconcile all generation-bound callsites and worker paths against the G54 manifest, identify any uncovered caller/table/query categories, and prepare a bounded implementation backlog that preserves every agreed feature. No implementation or test action is implied by this next step.