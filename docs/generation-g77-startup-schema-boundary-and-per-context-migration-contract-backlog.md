# G77 — startup schema boundary и per-context migration contract backlog

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический source review и контрактный backlog. Не является разрешением на DDL/DML, миграцию, тестирование, запуск worker или production cutover.

## 1. Цель и границы

G77 продолжает G75/G76: фиксирует все найденные startup schema entrypoints, отделяет безопасную readiness-проверку от изменения схемы и задаёт проверяемые контракты для S0/C1/P1/P2/PAY1/AI1/OPS1.

Проверка ограничена чтением исходников GitHub branch. Не подключались к SQLite/Neon/PostgreSQL, не запускали приложение, не импортировали модули в runtime, не читали строки БД, не выполняли тесты/compile/Actions. Поэтому выводы о module-import side effects — только по статическому просмотру доступных исходников, не runtime proof.

## 2. Проверенные источники и SHA

| Источник | Blob SHA | Что проверено |
|---|---|---|
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | imports и последовательность startup |
| storage.py | c09a051b452123071991cea517d53b124185d91b | init_db и legacy money migration |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e | init_commercial_db целиком |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | импортируемые router/handlers; module-level declarations |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | импортируемые router/worker; module-level declarations |
| app/polling.py | 7d5a01fedcbc110ea265987812608f8cdf103ac7 | middleware module |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | provider module configuration/functions |

## 3. Startup boundary: фактическая последовательность

Статически подтверждённая последовательность main.py:

1. Python импортирует стандартные и внешние библиотеки.
2. Добавляет app в sys.path.
3. Импортирует bot.router, polling middleware, storage.init_db, commercial_storage.init_commercial_db, commercial.router и reminder_worker.
4. Выполняет load_dotenv и читает BOT_TOKEN.
5. При вызове main() проверяет BOT_TOKEN.
6. Вызывает init_db().
7. Вызывает init_commercial_db().
8. Только после успешного возврата создаёт Bot и открывает Telegram-сессию, затем Dispatcher и workers.

### Выводы

- Есть два явных startup schema entrypoint: init_db() и init_commercial_db().
- init_db() создаёт базовые diagnostic tables и может запускать legacy money-schema migration; для PostgreSQL миграция меняет имена/типы/NULL/default и обновляет данные, для SQLite может rebuild user_answers.
- init_commercial_db() объединяет CREATE TABLE/INDEX, ALTER, backfill и UPDATE в одной функции и одной транзакционной области.
- Startup gate не является readiness-only: текущие функции реально меняют схему и данные.
- BOT_TOKEN проверяется до DB init, но Bot/Telegram session создаются после обоих initializer. Это снижает риск внешнего Telegram side effect до успешного DB init, но не делает startup migration безопасной или версионированной.
- Если первый initializer успешно изменил БД, а второй завершился ошибкой, startup частично применил изменения между двумя независимыми соединениями/транзакциями. Это требует отдельного recovery contract и не должно маскироваться общим startup success/failure.

## 4. Статический импортный аудит

В проверенных модулях bot.py, commercial.py, commercial_storage.py, ai_assistant.py и app/polling.py на верхнем уровне обнаружены импорты, константы, классы, функции, FSM states и router declarations. Явных вызовов init_db/init_commercial_db, DDL, DML или открытия DB connection на module top-level в просмотренных исходниках не найдено.

Ограничение: это не доказательство отсутствия любых побочных эффектов во всех транзитивных зависимостях. Полное подтверждение требует отдельного безопасного import-side-effect теста/проверки после разрешённого окна тестирования. До этого формулировка только «в проверенных исходниках прямые module-level DB initializer calls не выявлены».

## 5. Migration contract backlog — единый формат

Каждая migration unit обязана иметь:

- immutable migration_id и sequence;
- backend-specific artifact/checksum для SQLite и PostgreSQL;
- declared dependencies и bounded-context owner;
- exact preconditions и schema/data profile requirements;
- expand-only schema phase отдельно от backfill/repair;
- idempotent execution key и durable checkpoint;
- transactional или non-transactional classification;
- bounded batch size и resumable cursor;
- quarantine contract для неоднозначных/невалидных записей;
- exact postconditions, row disposition accounting и integrity checks;
- crash/restart/restore/rollback evidence;
- migration receipt с source revision, checksum, start/end, outcome и aggregate counts;
- no Telegram/AI/payment side effects during migration;
- explicit operator authorization bound to exact environment/branch/database and migration IDs.

Не допускаются автоматические значения для отсутствующих owner, generation, consent, plan, payment charge, subscription chain или provider usage.

## 6. S0 — schema registry и readiness

**Назначение:** отделить состояние схемы от бизнес-логики приложения.

Входы:
- frozen source commit;
- утверждённый baseline manifest;
- backend identifier;
- migration catalog с ID/sequence/checksum/dependencies;
- точный target environment identity.

Выходы:
- schema_migrations registry;
- read-only schema readiness report;
- список missing/extra/incompatible objects;
- список pending migrations без их выполнения;
- migration receipt только после отдельного authorized run.

Acceptance evidence:
1. Повторный readiness check не меняет schema/data.
2. Неизвестная версия/checksum даёт fail-closed.
3. Пропущенная зависимость блокирует запуск.
4. SQLite и PostgreSQL используют один semantic migration ID, но собственные проверяемые артефакты/checksums.
5. Readiness report не содержит секретов и финансовых payload.
6. Нельзя выполнить migration лишь из-за import или обычного startup.
7. App startup не включает workers, если schema не соответствует утверждённому baseline.

Блокеры: G46/S0 contract approval; exact baseline policy; owner approval; отдельное разрешение на disposable environment implementation.

## 7. C1 — consent evidence

**Назначение:** immutable policy-versioned evidence для privacy/terms/AI consent и отдельные актуальные проекции.

Входы:
- D-02 key identity/custody decision;
- D-03 consent semantics and retention decision;
- G34 lifecycle procedure/state approval;
- список policy versions, event types и evidence fields;
- source consent rows только после разрешённого read-only profile.

Выходы:
- append-only consent evidence ledger;
- projection tables для текущего состояния;
- явная связь consent event с user/generation/policy version/recorded_at/source;
- migration disposition: mapped-with-evidence / quarantine / excluded;
- revoke semantics и audit evidence.

Acceptance evidence:
1. Исторический projection row не превращается автоматически в grant event.
2. Нет implied consent и автоматического переноса согласия на новую generation.
3. Revoke является отдельным событием и не удаляет исторический факт grant/revoke.
4. Неизвестная policy version или отсутствующий proof -> quarantine/needs review.
5. Consent check использует точный актуальный generation/context и fail-closed.
6. AI consent revoke сериализован с AI provider request и final delivery fence.
7. Data deletion не стирает обязательную минимальную consent evidence вопреки утверждённой retention policy.

Блокеры: D-02, D-03, G34; законная retention policy и key custody не подтверждены.

## 8. P1 — product base и diagnostic linkage

**Назначение:** generation-scoped продуктовые записи: snapshots, plans, links, tasks, revisions, schedule events, expense breakdowns.

Входы:
- G34 lifecycle;
- D-07 product ownership and migration decision;
- D-08 exact key/constraint decision;
- final product table classification;
- UserDataContext and composite ownership key contract;
- read-only source profile and ambiguity report.

Выходы:
- parent-first schema for generation-scoped product records;
- composite ownership keys/FKs;
- deterministic mapping ledger;
- quarantine set for ambiguous legacy records;
- idempotent diagnostic finalization receipt contract;
- exact per-table source→target disposition.

Acceptance evidence:
1. Every PRODUCT read/write/delete carries immutable UserDataContext.
2. Ownership joins/UPSERT/delete predicates include user_id + generation_id (and generation_no where contract requires).
3. Parent/child FK rejects cross-user and cross-generation references.
4. Diagnostic finalization retry returns exact stored receipt and cannot duplicate snapshot/tasks.
5. plan_diagnostic_links is not migrated until PK/FK/unique shape and snapshot ownership are approved.
6. action_tasks.plan_id is never inferred solely from created_at; ambiguous links quarantine.
7. No synthetic plan/generation identifiers without deterministic evidence.
8. Row counts reconcile as migrated + quarantined + explicitly excluded = source eligible count.

Блокеры: G34, D-07, D-08, key custody for fingerprints, read-only source profile.

## 9. P2 — reminder settings, occurrences, queue and delivery

**Назначение:** разделить user preferences, generation-bound occurrences, durable leases and Telegram delivery.

Входы:
- P1 generation-bound tasks;
- D-03 consent/revocation policy;
- D-06 reminder unknown-send and delivery semantics;
- D-10 retention/access;
- exact timezone and scheduling policy;
- source queue profile.

Выходы:
- generation-bound reminder occurrence records;
- durable lease/fencing state;
- immutable delivery authorization tied to exact occurrence/context;
- delivery receipt or DELIVERY_UNKNOWN state;
- migrated preferences separately from queued occurrences.

Acceptance evidence:
1. No reminder is queued solely because a task is open.
2. No send occurs during migration/backfill.
3. User opt-in, current consent, active entitlement (where applicable), generation and due-time are rechecked before send.
4. Lease expiry does not permit blind duplicate send; unknown Telegram outcome becomes DELIVERY_UNKNOWN/reconciliation.
5. Revoke/delete prevents subsequent delivery through a final context fence.
6. User timezone/daily time are validated and invalid legacy values quarantined.
7. Old task_reminders are mapped only with exact task owner/generation proof; otherwise quarantine.

Блокеры: D-06, D-03, D-10, P1 and G34.

## 10. PAY1 — payment, subscription and entitlement

**Назначение:** сохранить payment context отдельно от product generation ownership; обеспечить exact Telegram charge/chain evidence.

Входы:
- D-01 payment/legal boundary;
- D-04 subscription and cancellation semantics;
- D-09 payment evidence/retention;
- D-10 operational access/retention;
- exact Telegram event/history evidence available through approved process;
- payment schema manifest and source profile.

Выходы:
- payment intents, immutable payment events and exact chain ledger;
- entitlement projection derived from verified payment evidence;
- cancellation/recovery/refund review states;
- migration disposition for orphan/ambiguous charges;
- no user-generation FK on PAYMENT records unless separately approved by explicit design.

Acceptance evidence:
1. PAYMENT rows are not deleted/reassigned as PRODUCT generation data.
2. Entitlement requires exact verified charge/payload/currency/amount/plan/chain evidence.
3. latest-created_at charge is not used as chain proof.
4. Tied timestamps or multiple candidate charges quarantine.
5. Cancellation uses exact Telegram original charge ID; last entitlement charge is not substituted.
6. Reconciliation is idempotent and uncertain provider outcomes remain pending/unknown.
7. Migration never calls Telegram API and never grants entitlement.
8. Payments, refunds, recoveries and chain cancellation reconcile to source evidence.

Блокеры: D-01, D-04, D-09, D-10; owner/legal/payment provider decisions.

## 11. AI1 — quota, global provider accounting and external operation identity

**Назначение:** разнести per-user generation quota, global provider spend, external side-effect journal and AI request lifecycle.

Входы:
- G42 global accounting design;
- G44 canonical AI request contract;
- D-02, D-05, D-08, D-09, D-10;
- provider pricing/version evidence;
- stable operation/accounting identity contract;
- exact source request/reconciliation profile.

Выходы:
- generation-scoped user quota ledger;
- non-deletable global provider accounting events/budget buckets;
- external operation journal with lease/fencing/UNKNOWN;
- AI request lifecycle record without prompt/answer/financial payload;
- request→provider usage→accounting→quota correlation.

Acceptance evidence:
1. Global spend survives product account deletion; user quota is generation-scoped.
2. Every provider call has stable operation_id propagated to provider adapter/reconciliation.
3. Provider call is outside DB transaction, with pre-provider and post-provider context fences.
4. UNKNOWN exposure is not released by TTL/restart and is not blindly retried.
5. AI consent revoke/delete shares lifecycle mutex and final Telegram delivery fence.
6. Provider usage and pricing version reconcile to accounting event; no unverified cost is silently settled.
7. Legacy APIs retained until all callers/tests migrated and owner approves removal.
8. SQLite/PostgreSQL parity covers reserve/claim/start/settle/unknown/reconcile/delete races.

Блокеры: G42/G44, D-02/D-05/D-08/D-09/D-10, adapter and integration tests.

## 12. OPS1 — lifecycle, operation journal and deletion ledger

**Назначение:** координировать generation open/close, privacy revoke, account deletion, recovery and tombstone replay.

Входы:
- G34 approved lifecycle state machine and immutable versioned procedure registry;
- D-01/D-02/D-03/D-07;
- generation/external operation repository contracts;
- deletion ledger/tombstone semantics;
- all PRODUCT/CONSENT/AI/REMINDER dependent cleanup steps.

Выходы:
- durable generation mutex/state;
- lifecycle operation + step journal + audit + outbox;
- external operation journal independent from lifecycle journal;
- deletion ledger receipt/tombstone;
- bounded resumable cleanup procedure and startup/restore replay protocol;
- final postcondition report.

Acceptance evidence:
1. All user data mutations are serialized through per-user lifecycle fence.
2. CLOSING blocks new product/AI/reminder work before destructive cleanup.
3. External non-idempotent step with expired lease becomes UNKNOWN/NEEDS_REVIEW, never blind retry.
4. Deletion ledger receipt is durable before destructive cleanup completion is acknowledged.
5. Restore applies tombstones/replay before workers or data-bearing handlers are enabled.
6. Cleanup is idempotent, bounded, resumable and auditable without storing sensitive payloads.
7. Final CLOSED state requires exact zero/allowed residual postconditions and all dependent contexts reconciled.
8. PAYMENT evidence is preserved according to approved legal retention, not erased as product data.

Блокеры: G34 (hard prerequisite), D-01/D-02/D-03/D-07, concrete SQLite/PostgreSQL adapters.

## 13. Cross-unit execution dependency and parallelization

| Order | Unit | Can prepare in parallel | Must wait for |
|---|---|---|---|
| 1 | S0 | source manifest review; backend artifact inventory | baseline/registry approval |
| 2 | C1 | consent policy inventory; key-custody options | D-02/D-03/G34 |
| 3 | P1 | DTO/repository contracts; synthetic test design | G34/D-07/D-08 and C1 semantics |
| 4 | PAY1 | payment event inventory and evidence contract | D-01/D-04/D-09/D-10 |
| 5 | P2 | queue/delivery protocol and failure cases | P1 + D-06/D-03/D-10 |
| 6 | AI1 | accounting model and provider correlation design | G42/G44 + C1 + D-05/D-09 |
| 7 | OPS1 | operation procedure registry draft and replay matrix | G34 + D-01/D-02/D-03/D-07 |

Semantic order is not a physical DDL execution plan. Final FK/migration sequence requires approved DDL and authorized read-only profile.

## 14. Additional startup risks and corrections required

1. **Two initializer transactions:** init_db and init_commercial_db are called sequentially. A failure in the second does not roll back the first. Need startup migration coordinator with durable receipts and resumable state.
2. **Inline legacy money migration:** init_db currently performs schema inspection and, when explicitly enabled, SQLite table rebuild or PostgreSQL ALTER/UPDATE. Move to versioned migration units; ordinary startup should only assert readiness.
3. **Mixed-context initializer:** init_commercial_db must be decomposed by ownership, not moved intact into one migration.
4. **Backfill before schema readiness:** task_reminders insert is executed before legacy column checks and before generation-aware occurrence policy.
5. **Unsafe plan grouping:** plan_id derived from user_id + created_at is not deterministic ownership evidence.
6. **Unsafe payment chain selection:** last_payment_charge_id selected by user_id + created_at DESC does not prove exact subscription chain.
7. **AI schema mixed ownership:** ai_usage/ai_requests/reconciliation schema cannot be promoted as-is into generation product ownership.
8. **Readiness/worker order:** workers must remain disabled until all required migration receipts, restore replay and final schema readiness are verified.
9. **Import side effects:** no direct top-level DB initializer calls were found in reviewed modules; still require a future automated import-side-effect guard across full dependency graph.

## 15. Release gate and current decision state

- G34: OPEN.
- D-01–D-10: OPEN; no owner approval inferred.
- S0/C1/P1/P2/PAY1/AI1/OPS1: contract backlog only; no unit implemented as migration.
- G75/G76 findings remain valid.
- No DB schema/data state was inspected.
- No tests, compile checks or Actions were run.
- No production, Infrlo, Neon, Telegram, payment provider, AI provider, secret, deployment or PR workflow was touched.
- Old Infrlo SQLite data remains out of migration scope.
- Release status remains NO-GO until applicable owner decisions, adapters, authorized isolated DB evidence, integration/regression tests, legal/payment/security gates and explicit owner Go are complete.

## 16. Следующий безопасный шаг

После G77 следующий статический пакет — G78: точная карта обеих initializer функций и target readiness API (function-by-function extraction checklist), включая минимальный безопасный startup contract и перечень модулей, которые должны быть import-side-effect free. Реализация и исполнение остаются заблокированы до соответствующих approvals/permissions.
