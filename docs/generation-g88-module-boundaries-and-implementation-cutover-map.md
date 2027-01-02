# G88 — Карта модулей реализации, границы зависимостей и безопасный cutover

**Статус:** STATIC IMPLEMENTATION ARCHITECTURE  
**Дата:** 2026-12-23  
**Ветка:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Основа:** G34, G42, G79, G80, G86, G87 и текущий inventory дерева репозитория.  
**Ограничения:** только архитектурное проектирование. Код, схема БД, миграции, тесты, Actions, Neon, Infrlo, Telegram, AI provider, production и PR workflow не изменялись.

## 1. Зачем нужен G88

G79 определил порядок зависимостей, G80 — функции и caller conversion, G86 — реальные transaction boundaries, G87 — Saga шаги и recovery. G88 связывает это с конкретной структурой модулей и правилами импортов, чтобы реализация не превратилась в новый монолит или набор циклических зависимостей.

Цель — постепенно заменить прямые user_id-only storage вызовы на context-bound repositories/coordinators, сохранив полный продуктовый scope и существующие платежные гарантии.

## 2. Текущее состояние файлов

### 2.1 Существующие pure contracts / domain modules

| Файл | Текущая роль | Чего пока нет |
|---|---|---|
| `generation_models.py` | generation state, immutable UserDataContext, fingerprints, typed domain errors | durable DB implementation and full lifecycle runtime |
| `generation_repository.py` | backend-neutral GenerationRepository/UoW Protocol | SQLite/PostgreSQL adapters |
| `product_repository.py` | Product DTOs and separated product repository Protocols | concrete adapters and production caller migration |
| `reminder_repository.py` | ReminderOccurrence, lease/authorization/receipt Protocols | durable queue and delivery implementation |
| `external_operation.py` | external operation state machine, lease/fencing, UNKNOWN | persistence and provider integration |
| `external_operation_repository.py` | external operation UoW/repository Protocol | concrete DB adapters |
| `external_operation_coordinator.py` | pure coordinator for operation transitions/locks/audit | concrete repository and caller integration |
| `product_repository_contract_fakes.py` | in-memory fake for selected product contracts | real backend parity |
| `external_operation_contract_fakes.py` | in-memory fake for external operation contracts | DB contract/fault tests |
| `storage.py` | legacy DB connection factory, profile/progress storage, backend selector | readiness-only startup boundary; legacy storage is still directly imported |
| `commercial_storage.py` | mixed payment/product/reminder/AI storage and initializer | bounded-context adapters and separated migrations |
| `bot.py`, `commercial.py` | Telegram handlers and workers | full context-bound coordinator/repository callsites |
| `main.py` | startup and worker lifecycle | readiness-only startup and explicit migration runner |

The inventory does not imply these modules are fully production-ready. Existing Protocols and pure models do not provide persistence by themselves.

## 3. Целевая модульная структура

Предлагаемая структура — логическое разделение, не требующее немедленного переноса всех файлов. Новые adapters следует добавлять отдельными модулями, не расширяя `storage.py`/ `commercial_storage.py` до универсального слоя.

```text
domain/
  generation_models.py
  external_operation.py
  product_models.py              # если DTO позднее потребуется отделить

contracts/
  generation_repository.py
  product_repository.py
  reminder_repository.py
  external_operation_repository.py
  payment_repository.py          # новый контракт после PAY1 approval
  ai_accounting_repository.py    # новый контракт после G42 approval

application/
  generation_operation_coordinator.py
  external_operation_coordinator.py
  product_coordinator.py         # новый orchestration boundary
  reminder_coordinator.py        # новый claim/authorize/receipt flow
  payment_coordinator.py         # новый payment Saga coordinator
  ai_request_coordinator.py      # G44 canonical coordinator
  startup_readiness.py           # read-only checks only
  migration_runner.py            # explicit, operator-invoked migrations

adapters/
  sqlite/
    generation_repository.py
    product_repository.py
    reminder_repository.py
    external_operation_repository.py
    payment_repository.py
    ai_accounting_repository.py
  postgres/
    generation_repository.py
    product_repository.py
    reminder_repository.py
    external_operation_repository.py
    payment_repository.py
    ai_accounting_repository.py

handlers/
  bot.py                         # Telegram presentation/orchestration only
  commercial.py                  # Telegram presentation/orchestration only

workers/
  reminder_worker.py
  operation_recovery_worker.py
  payment_reconciliation_worker.py
  ai_reconciliation_worker.py

legacy/
  storage.py                     # временный compatibility boundary
  commercial_storage.py          # временный compatibility boundary
```

Эта структура — целевая карта, не требование создать все файлы сразу. Не следует перемещать текущие файлы массово до стабилизации импортов и тестовой инфраструктуры.

## 4. Направление зависимостей и запреты

Разрешённое направление:

1. `domain` не импортирует application, adapters, handlers, Telegram, psycopg/sqlite drivers или environment variables.
2. `contracts` импортируют только domain DTO/errors и стандартные typing/context abstractions.
3. `application` зависит от contracts/domain через constructor injection; не импортирует concrete DB driver или Telegram client.
4. `adapters` реализуют contracts; знают SQL/driver details, но не импортируют handlers.
5. `handlers` вызывают application coordinators; не вызывают legacy storage напрямую после cutover.
6. `workers` вызывают coordinators и gateways; не выполняют произвольные SQL запросы.
7. `main.py` собирает dependencies, проверяет readiness и запускает workers; не содержит бизнес-правил и не выполняет DDL автоматически.

**Запрещено:**
- domain → storage/adapters;
- adapters → bot/commercial handlers;
- repositories → Telegram/AI network;
- открытая DB transaction во время сетевого вызова;
- глобальный connection factory, скрыто читающий production env внутри тестируемого adapter;
- product generation lock внутри PAYMENT repository;
- PAYMENT row с generation_id без отдельного одобренного основания;
- импорт с побочным эффектом: DB connect, DDL, worker start, provider call;
- fallback на legacy storage после ошибки нового repository, если это может обойти consent/generation fence.

## 5. Composition root и backend injection

### 5.1 Runtime composition

`main.py` должен:
1. прочитать конфигурацию backend без вывода секретов;
2. создать connection factory;
3. создать adapter instances;
4. создать repositories;
5. создать coordinators и gateways;
6. выполнить read-only `assert_runtime_ready`;
7. только после успешной проверки запустить bot polling и workers.

Никакая миграция не выполняется неявно в startup. Схема создаётся отдельной командой migration runner после подтверждения target environment.

### 5.2 Adapter constructor contract

Каждый adapter получает явно:
- connection_factory;
- clock/ID factory, если нужно;
- backend-specific options;
- schema version/readiness expectations.

Adapter не должен самостоятельно читать `DATABASE_URL`, `SQLITE_DB_PATH`, выбирать production branch или создавать БД. Connection factory выбирается composition root и передаётся внутрь.

SQLite и PostgreSQL должны реализовывать один и тот же contract:
- единый lock order;
- одинаковая атомарность UoW;
- exact CAS/rowcount;
- rollback при исключении;
- bounded scan;
- no nested UoW;
- no network in UoW;
- schema readiness is read-only.

## 6. Модульная ответственность по bounded context

### S0 — schema baseline / readiness

**Модули:** `startup_readiness.py`, `migration_runner.py`, adapters metadata.

- Readiness только читает версию схемы, обязательные таблицы/indexes/constraints и parity marker.
- Migration runner применяет заранее утверждённые версии в точной целевой БД.
- `storage.init_db()` и `commercial_storage.init_commercial_db()` не должны оставаться runtime schema mutators.
- Никакой startup backfill и data repair.
- Любая миграция имеет version receipt, preflight, postconditions и rollback/forward-recovery plan.

**Gate:** G70 и G75–G78; S0 должен быть завершён до domain adapters.

### OPS1-F + C1 — generation/consent lifecycle foundation

**Модули:** `generation_models.py`, `generation_repository.py`, concrete generation adapters, `generation_operation_coordinator.py`, lifecycle journal adapter.

- Shared per-user/generation lifecycle mutex.
- Immutable UserDataContext capture once.
- ACTIVE → CLOSING durable fence.
- Consent evidence and explicit versioning.
- One unresolved close operation per generation.
- Deletion ledger event/receipt reference.
- Product writers and AI reservations use same lifecycle fence.
- Payment lock remains independent.

**Gate:** G34 approval + D-01/D-02/D-04/D-07/D-08/D-10 where applicable; exact owner matrix remains authoritative.

### PAY1 — payment integrity and Saga

**Модули:** new `payment_repository.py`, payment adapters, `payment_coordinator.py`, payment reconciliation worker.

- Keep payment intent, payment ledger, Telegram inbox, subscription projection and chain under a Payment UoW for local transitions.
- Keep external Telegram cancellation/refund outside DB transaction.
- Persist durable operation before external call.
- UNKNOWN/reconciliation and operator review.
- Durable post-activation job for Premium plan expansion.
- Do not generation-scope payment rows by default.
- Retain confirmed payment history during product deletion.

**Gate:** S0; PAY1 can progress independently from P1 after S0, but destructive/payment production actions still need separate approval.

### P1 — core product repository

**Модули:** existing `product_repository.py`, SQLite/PG product adapters, `product_coordinator.py`.

- Profile/progress/snapshot.
- Diagnostic finalization receipt and HMAC key version.
- Plans/tasks/revisions/diagnostic links.
- Complete/reschedule/rebalance with schedule event.
- All methods require immutable UserDataContext.
- One Product UoW for related task + schedule + reminder local writes.

**Gate:** OPS1-F + C1; approved table ownership and migration mapping.

### P2 — reminder queue and delivery

**Модули:** existing `reminder_repository.py`, reminder adapters, `reminder_coordinator.py`, `workers/reminder_worker.py`.

- Durable occurrence identity.
- Claim lease/fencing.
- Final context/consent/entitlement authorization.
- Telegram send outside transaction.
- Delivery receipt or UNKNOWN.
- Advance exact occurrence only after policy-approved outcome.
- Worker is stateless between polls; DB is source of truth.

**Gate:** P1 and OPS1-F; D-03/D-06/D-10 as identified in owner matrix.

### AI1 — AI request and global accounting

**Модули:** new `ai_accounting_repository.py`, AI adapters, `ai_request_coordinator.py`, AI reconciliation worker.

- Separate per-user quota from global provider spend.
- Stable operation_id shared by AI request/accounting/external operation.
- Capture immutable context and consent evidence.
- Reserve budget and quota before provider call.
- Provider call outside transaction.
- Settlement, no-charge release or UNKNOWN.
- Final generation/consent/entitlement delivery fence.
- Keep financial prompt/answer outside journals and audit events.

**Gate:** C1 + OPS1-F + G42/G44 and D-02/D-05/D-08/D-09/D-10.

### OPS1-C — close saga and restore replay

**Модули:** lifecycle coordinator, lifecycle repository, deletion ledger adapter, recovery worker, startup replay gate.

- Close operation procedures privacy_revoke.v1/account_delete.v1.
- Bounded generation cleanup.
- External step reconciliation.
- Deletion ledger receipt and backup replay.
- Operator review and final postconditions.
- No new generation until close completes and explicit new consent captured.

**Gate:** concrete C1/P1/P2/AI1/PAY1 contracts/adapters; must be last among close dependencies.

## 7. Legacy compatibility and cutover strategy

### Phase A — shadow construction
- Build new adapters alongside current storage modules.
- No handler routing change.
- Use isolated test DB only after authorization.
- Compare read-only query results and schema readiness; do not dual-write product data without an approved consistency design.

### Phase B — domain-by-domain cutover
- Move one bounded context at a time.
- Each caller passes immutable context/coordinator API.
- No fallback to user_id-only legacy writer after context validation failure.
- Keep payment boundary independent.
- Maintain explicit compatibility facade only where semantics are identical and safe.

### Phase C — zero legacy caller gate
- Re-run AST/callgraph and function/table inventory.
- Require zero unapproved direct calls to legacy product storage APIs.
- Check indirect imports and dynamic dispatch.
- Confirm all 140 G54 caller rows / 156 direct calls have closure evidence or an approved exception.
- Only then mark legacy API deprecated.

### Phase D — retire legacy paths
- Delete/disable legacy APIs only after test migration, SQLite/PG parity and owner approval.
- Never remove legacy APIs merely because static search finds no production caller; existing tests may depend on them.

## 8. Suggested implementation packages

| Package | Scope | Dependencies | Exit evidence |
|---|---|---|---|
| M0 | Owner decision freeze and schema ownership approval | G34, D-01–D-10 | signed decision register; approved physical manifest |
| M1 | S0 migration/readiness infrastructure | M0 | read-only readiness tests; explicit migration receipt tests |
| M2 | OPS1-F + C1 adapters and lifecycle fence | M1 | concurrency tests for revoke vs all writers |
| M3 | Payment UoW + cancellation/refund operation journal | M1 | payment duplicate/unknown/reconcile tests |
| M4 | P1 product adapters and diagnostic receipt | M2 | 38+ journey cases plus receipt crash matrix |
| M5 | P2 reminder occurrence queue/worker | M2 + M4 | send crash/lease/revoke race tests |
| M6 | AI1 global accounting and coordinator | M2 + G42/G44 + M3 contracts where needed | provider unknown, budget race, revoke/delivery fence tests |
| M7 | OPS1-C close saga, deletion ledger, restore replay | M2 + M3 + M4 + M5 + M6 | deletion/restore fault injection and operator recovery |
| M8 | Full regression, parity, release evidence | M7 | 100% mandatory acceptance evidence, owner Go |

M3 and M4 can be developed in parallel only after S0 and shared ownership contracts are frozen. M5 depends on P1 and lifecycle fence. M6 depends on lifecycle fence and G42/G44. M7 must not be pulled forward ahead of concrete adapters.

## 9. File ownership matrix

| Existing/proposed file | Owner | Allowed responsibility | Must not contain |
|---|---|---|---|
| `generation_models.py` | Domain | immutable state/value objects | SQL, env, Telegram |
| `external_operation.py` | Domain | state machine/lease transitions | persistence/network |
| `*_repository.py` | Contracts | DTOs/Protocols/UoW interfaces | driver-specific SQL |
| `adapters/*` | Infrastructure | SQL, locking, rowcount, schema checks | Telegram handlers/business presentation |
| `*_coordinator.py` | Application | transaction orchestration and fences | raw SQL/driver connection ownership |
| `bot.py`, `commercial.py` | Presentation | parse Telegram updates, render response, invoke coordinators | direct multi-table SQL and provider accounting |
| `workers/*` | Background application | bounded polling, claim/execute/finish | in-memory source of truth |
| `main.py` | Composition root | dependency wiring, readiness, lifecycle | DDL, domain policy, ad hoc data repair |

## 10. Circular dependency and transaction hazards

- Payment coordinator must not import generation coordinator; both may depend on a small application-level operation abstraction, but payment scope remains independent.
- AI coordinator may depend on generation fence, AI accounting, external operation and delivery ports; repositories must not import AI coordinator.
- Reminder coordinator may depend on generation fence and reminder queue, but not payment internals; entitlement is queried through a narrow port.
- Lifecycle close coordinator may invoke payment port for exact subscription cancellation, but payment adapter must not call back into lifecycle coordinator.
- Product UoW may write task reminders as part of local product atomicity; reminder delivery queue is a separate repository.
- Startup readiness must not call migration runner. Migration runner must not start workers.
- No coordinator may hold an open UoW across an awaited network call.
- No repository method may open a hidden nested transaction.

## 11. Verification gates

Before any runtime cutover:
1. Source-level import graph has no forbidden dependency edges/cycles.
2. Every adapter passes the same protocol contract tests.
3. SQLite and PostgreSQL have parity for isolation, locking, rowcount and rollback.
4. UoW exception always rolls back; clean exit commits once.
5. External side effects occur only after durable intent commit and outside UoW.
6. UNKNOWN and expired lease never auto-retry.
7. Every user-data read/write has immutable generation context.
8. All final data-bearing deliveries have exact current consent/generation/entitlement fence.
9. Payment rows and global AI accounting are not accidentally deleted with product generation.
10. Restore replay runs before polling/workers and blocks startup on incomplete evidence.
11. All 140 caller rows/156 calls reconciled.
12. All mandatory acceptance tests pass in isolated test DB and owner approves cutover.

## 12. Current status / blockers

- Pure domain models and several Protocols exist.
- Concrete generation/product/reminder/external-operation DB adapters do not yet exist.
- No shared durable lifecycle mutex is integrated with current product/AI callers.
- G42 global AI accounting is a design document, not a concrete ledger.
- G44 AI coordinator is a canonical contract, not integrated runtime.
- Payment current code has local atomic UoWs and some inbox/refund reconciliation, but no unified durable Saga journal across all external operations.
- Startup initializers still create/alter/backfill schema/data; readiness-only separation is not implemented.
- G34 and D-01–D-10 remain unapproved.
- Runtime tests and isolated DB parity evidence are absent.

Release remains **NO-GO**. No feature is removed or deferred; the sequence is dependency order, not a scope reduction.

## 13. Итог

G88 establishes a modular implementation path: domain → contracts → application coordinators → injected adapters → handlers/workers. It keeps short local transactions inside UoWs, network calls outside them, and recovery state in durable journals. It also prevents payment and global AI accounting from being accidentally coupled to product-data deletion.

**Изменение репозитория в G88:** только этот документ. Runtime-код, схемы и поведение продукта не менялись.
