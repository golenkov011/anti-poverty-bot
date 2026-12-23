# Generation Foundation — implementation blueprint

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: поэтапная подготовка реализации. G0/G1 domain/contracts source files созданы; G2 SQLite, G3 PostgreSQL, G4 Coordinator и G5 durable operation journal/recovery описаны как design-only. Адаптеры, DDL, миграции и окружения не подключались/не изменялись. Тесты и GitHub Actions не запускались.

Связанные документы:
- `docs/generation-foundation-spec.md`
- `docs/generation-repository-contract.md`
- `docs/generation-close-saga.md`
- `docs/generation-transaction-concurrency-audit.md`
- `docs/generation-callsite-implementation-map.md`
- `docs/generation-migration-matrix.md`
- `docs/generation-callsite-fence-audit.md`
- `docs/generation-sql-query-fence-audit.md`
- `docs/generation-sqlite-adapter-design.md`
- `docs/generation-postgres-adapter-design.md`
- `docs/generation-coordinator-design.md`
- `docs/generation-operation-journal-recovery-design.md`
- `docs/generation-g6-product-integration-map.md`
- `docs/generation-g7-test-coverage-matrix.md`

## 1. Назначение

Документ сводит уже подготовленные контракты в исполнимый порядок разработки Generation Foundation. Он не вводит новую политику хранения и не разрешает включать закрытие/удаление поколений в production.

Foundation должен гарантировать, что продуктовые операции привязаны к одному неизменяемому поколению данных пользователя. После перехода поколения в `closing` новые операции с ним запрещены; старый FSM, callback, AI-ответ или reminder не может незаметно продолжить работу в новом поколении.

**Не входит в Foundation:** Telegram Stars ledger, возвраты и отмены платежей, юридическое решение о сроках хранения, выбор независимого deletion-ledger провайдера и ключевого хранилища. Эти границы остаются отдельными.

## 2. Архитектурная форма

Предлагаемые модули:

| Модуль | Ответственность | Запрещённая ответственность |
|---|---|---|
| `generation_models.py` | Enum, immutable context, records, typed errors | SQL, сетевые вызовы |
| `generation_repository.py` | State machine, точные запросы поколений, backend adapters, транзакционные fences | Вызовы Telegram/AI/ledger |
| `generation_coordinator.py` | Создание/активация/закрытие, идемпотентность, orchestration локальных этапов | Скрытая смена context, платёжная логика |
| `deletion_ledger.py` | Provider-independent Protocol и типизированные receipts | Выбор провайдера/секретов без решения владельца |
| `generation_migrations.py` (позже) | Явные versioned expand/backfill/contract migrations | Автоматическое изменение схемы на каждом старте |

Первые три модуля можно реализовать как изолированное ядро после согласования интерфейса. Реальный внешний ledger adapter и миграционный запуск остаются заблокированы до закрытия соответствующих решений.

## 3. Типы и публичный контракт

Контракт моделей:

```python
@dataclass(frozen=True, slots=True)
class UserDataContext:
    user_id: int
    generation_id: UUID
    generation_no: int
    consent_version: str
    captured_at: datetime

class GenerationState(StrEnum):
    OPENING = "opening"
    ACTIVE = "active"
    CLOSING = "closing"
    CLOSED = "closed"
    REPLAY_REQUIRED = "replay_required"
```

Контекст создаётся один раз на границе одного update/command/callback/job. `captured_at` — диагностическое поле, а не разрешение на операцию. Низкоуровневые методы не должны искать «текущее поколение» заново по одному `user_id`.

Минимальный интерфейс repository:

```python
class GenerationRepository(Protocol):
    def get_active_context(self, user_id: int) -> UserDataContext | None: ...
    def get_generation(self, user_id: int, generation_id: UUID): ...
    def require_active(self, ctx: UserDataContext, *, for_update: bool = False): ...
    def create_opening_generation(
        self, user_id: int, consent_version: str, operation_id: UUID
    ): ...
    def activate_generation(
        self, user_id: int, generation_id: UUID, operation_id: UUID
    ): ...
    def prepare_close(
        self, ctx: UserDataContext, reason: str, operation_id: UUID
    ): ...
    def mark_replay_required(
        self, user_id: int, generation_id: UUID, operation_id: UUID
    ) -> None: ...
    def finalize_close(self, intent, ledger_receipt_id: str): ...
    def list_unresolved_operations(self, *, limit: int = 100): ...
```

Идемпотентные переходы принимают `operation_id` и canonical request fingerprint. Повтор с тем же ID и тем же fingerprint возвращает прежний результат; тот же ID с другим payload возвращает typed conflict.

Типизированные ошибки: `GenerationNotFound`, `GenerationNotActive`, `GenerationContextMismatch`, `GenerationConflict`, `GenerationAlreadyExists`, `GenerationOperationConflict`, `GenerationStorageUnavailable`, `GenerationSchemaNotReady`, `GenerationLedgerUnavailable`, `GenerationIntegrityError`. Инфраструктурная ошибка не маскируется под отсутствие поколения.

## 4. Состояния и переходы

| Переход | Разрешён только если |
|---|---|
| отсутствует → `opening` | получено явное согласие, есть уникальный operation ID и согласованная consent evidence |
| `opening` → `active` | выполнены schema/evidence проверки и подтверждён обязательный ledger receipt по утверждённой политике |
| `active` → `closing` | точный context совпадает; close intent durable; операция сериализована с product writers |
| `closing` → `closed` | локальная generation-scoped очистка/изоляция проверена и ledger receipt подтверждён |
| `closing` → `replay_required` | внешний результат неизвестен, ledger/БД недоступны или требуется reconciliation |

`closed` терминален. Повторное согласие создаёт новый UUID и следующий номер поколения. Запрещены автоматическое открытие по `/start`, перенос старого FSM, AI consent, финансовых данных, планов или напоминаний.

## 5. Целевая локальная схема

Концептуальные таблицы, не готовый SQL для применения:

### `user_data_generations`

- `generation_id` — UUID/TEXT primary key;
- `user_id` — внутренний subject;
- `generation_no` — монотонный номер;
- `state` — строгое значение из state machine;
- `consent_version`;
- `created_at`, `activated_at`, `closed_at`, `updated_at`;
- `close_reason`, `ledger_event_id`;
- при необходимости `row_version` для compare-and-set.

Ограничения: unique (`user_id`, `generation_no`); не более одного незакрытого поколения на пользователя. Реализация ограничения должна быть проверена отдельно для SQLite и PostgreSQL. Нельзя считать partial unique index одинаково переносимым без реального parity test.

### `generation_operation_intents`

- `intent_id`, `generation_id`, `user_id`, `operation`, `status`;
- `ledger_event_id` unique;
- `request_fingerprint`;
- `created_at`, `updated_at`, `completed_at`;
- безопасный `failure_code`.

Не хранить финансовые ответы, prompt, текст переписки, charge ID, invoice payload, токены или connection strings.

### Generation binding существующих таблиц

Продуктовые таблицы из DDL source map получают `generation_id`; ключи и связи пересматриваются согласно migration matrix. Особые случаи:
- `user_answers`, `diagnostic_progress`: текущий PK только по `user_id`, потребуется generation-aware ключ;
- `user_reminders`, consent projections, `expense_breakdowns`: текущая уникальность по пользователю должна стать поколенческой;
- `ai_usage`: текущий composite key (`user_id`, `period`) меняется на (`generation_id`, `period`) для персональной квоты; общий service-spend ledger не должен сбрасываться при новом поколении;
- tasks, revisions, links, schedule events и reminders должны ссылочно принадлежать одному поколению;
- payment tables не получают generation ID механически; checkout origin и retention требуют отдельной policy decision.

## 6. Транзакционный протокол

### 6.1 Product read/write

Операция получает уже созданный immutable context. Внутри одной транзакции:
1. Захватывает generation lock точной пары `user_id + generation_id`.
2. Повторно читает строку после получения блокировки.
3. Проверяет `generation_no`, `consent_version`, `state == active`.
4. Выполняет SQL только с точным `user_id AND generation_id`.
5. Проверяет rowcount/ожидаемую версию.
6. Commit; при любой ошибке rollback.

Запрещено делать `require_active` в одной транзакции, а запись — в другой без повторной проверки и блокировки. Все чувствительные чтения также должны быть scoped.

### 6.2 PostgreSQL adapter

- В write unit-of-work: `SELECT ... FOR UPDATE` по точному generation key.
- Состояние читается после получения row lock.
- Lock order: generation → product rows в стабильном порядке → intent/operation row → commit.
- Deadlock/serialization retry разрешён только для полностью идемпотентной транзакции с повторным выполнением всего unit-of-work.
- Сетевой I/O никогда не выполняется под row lock.

### 6.3 SQLite adapter

- Write unit-of-work начинает `BEGIN IMMEDIATE` до чтения generation state.
- Все product writers и close coordinator используют тот же протокол.
- Вложенные методы принимают уже открытый connection/unit-of-work; не открывают отдельные соединения и не делают скрытый commit.
- Busy timeout/retry ограничен и документирован; ошибка блокировки не превращается в разрешение.
- Network I/O не выполняется внутри транзакции.

Общие методы должны скрывать backend-различия, но контрактные тесты обязаны проверять фактическое поведение на обоих движках.

## 7. Close coordinator и внешние side effects

Закрытие — saga, не распределённая ACID-транзакция.

1. Получить exact active context.
2. Под generation lock создать/проверить idempotent close intent и перевести поколение в `closing`.
3. Новые product writes, reminder claims и AI dispatch для этого поколения отклоняются.
4. Разобрать уже начатые операции по типу: дождаться безопасного завершения либо зафиксировать unknown/reconciliation outcome. Не держать DB lock во время HTTP.
5. Записать close event во внешний независимый ledger по стабильному event ID и проверить durable receipt.
6. Выполнить локальную очистку/изоляцию строго по `generation_id`, проверить остатки и связи.
7. Зафиксировать `closed` и completed intent атомарно локально.
8. При неопределённости оставить доступ заблокированным в `closing`/`replay_required`; не заявлять пользователю успех и не создавать новый event ID при повторе.

Для account deletion Telegram cancellation — отдельный точный payment workflow. Replay никогда не вызывает Telegram cancellation API повторно.

### Reminder race

Due envelope обязан включать `generation_id` и точный reminder/task identity. Нужен durable send claim/lease. Close запрещает новые claims и согласует уже выданные leases. Простая повторная SELECT-проверка перед `send_message` не устраняет race между проверкой и HTTP вызовом. Семантика уже начатой отправки должна быть зафиксирована до включения функции.

### AI race

AI request, reservation, settlement и delivery привязаны к исходному context. До provider call проверяются active generation, privacy consent, отдельное AI consent, subscription и budget. После ответа и до settlement/delivery проверяется тот же generation. Поздний ответ закрытого поколения не отправляется и не засчитывается в квоту нового поколения; стоимость/неизвестный исход остаются отдельной reconciliation записью по утверждённой retention policy.

## 8. Порядок реализации по пакетам

| Пакет | Состав | Критерий готовности |
|---|---|---|
| G0 — models | enums, immutable context, typed errors, state transition validation, fingerprint helper | чистые unit tests; без SQL и побочных эффектов. **Код и тесты подготовлены; выполнение тестов ожидает разрешённого окна.** |
| G1 — repository protocol | interfaces, immutable records, transaction/UoW contract, exact-context validator, bounded recovery scan | **Интерфейс и contract-shape tests подготовлены; реальные backend adapters и runtime tests ещё не выполнены.** |
| G2 — SQLite adapter | generation reads, BEGIN IMMEDIATE, CAS transitions, idempotency | реальные SQLite contract/concurrency tests проходят на временной копии |
| G3 — PostgreSQL adapter | row locks, rowcount/CAS, unique constraints | реальные PostgreSQL contract/concurrency tests проходят на отдельной тестовой БД |
| G4 — coordinator | opening/activate/close intent orchestration, recovery states | crash-point/fault-injection tests; без production activation |
| G5 — core context propagation | diagnostic profile/progress/finalize paths | полный callsite coverage и отсутствие user-only product SQL |
| G6 — product/worker propagation | plans/tasks/reminders/expenses/AI/FSM envelopes | stale FSM, send lease, AI post-provider fence tests |
| G7 — migration rehearsal | schema expand, legacy mapping, batch backfill, validation, dual-read | SQLite/Postgres parity, counts/orphans/uniqueness checks |
| G8 — ledger adapter/replay | provider adapter, receipt verification, restore replay | provider, region, key custody и recovery утверждены; replay idempotent |
| G9 — activation | destructive workflows and production enablement | отдельное письменное approval владельца после всех mandatory gates |

Пакеты можно разрабатывать параллельно только там, где интерфейсы уже зафиксированы; интеграция идёт через G0/G1 contracts. Нельзя начинать G9 автоматически после прохождения тестов.

## 9. Файловая карта изменений

| Файл | Планируемое изменение |
|---|---|
| новый `generation_models.py` | типы и ошибки |
| новый `generation_repository.py` | SQLite/Postgres adapters, unit-of-work, CAS/state queries |
| новый `generation_coordinator.py` | идемпотентные lifecycle transitions |
| новый `deletion_ledger.py` | Protocol/receipt types; provider позже |
| `storage.py` | принимать context во всех profile/progress/diagnostic product methods; точные predicates |
| `commercial_storage.py` | generation-scope plans/tasks/reminders/expenses/AI/consent; payment boundary оставить отдельно |
| `bot.py` | создать context на update boundary; привязать FSM и lifecycle handlers |
| `commercial.py` | передавать context в paid flows; AI/checkout границы явно отделить |
| `main.py` | startup schema/replay gate до polling и workers; worker envelopes |
| `tests/test_generation_*.py` | model, repository, concurrency, migration, replay contracts |
| `tests/test_postgres_integration.py` | реальные PostgreSQL contract и race tests |
| docs | inventory, migration matrix, runbooks и readiness gates синхронизировать |

Это карта изменений, не утверждение, что перечисленные файлы уже изменены.

## 10. Legacy backfill и безопасная миграция

1. Сначала повторно сверить source DDL, все динамические SQL/JOIN/subqueries и реальные read-only профили SQLite/PostgreSQL.
2. Утвердить по каждой таблице ownership, key transition, retention и delete semantics.
3. Выполнить только expand migration: nullable generation columns + generation tables + временные индексы. Старые PK/данные не удалять.
4. Создать legacy generation только для однозначно сопоставимых строк; не считать старое согласие действующим без проверки актуальной версии.
5. Backfill пакетами с checkpoint и повторяемостью; parent rows раньше children.
6. Orphan/ambiguous rows помещать в quarantine/review, не угадывать.
7. Проверить counts, nulls, orphans, cross-user links, duplicate natural keys и контрольные агрегаты.
8. Провести dual-read на тестовом контуре; расхождение блокирует продвижение.
9. Только после доказательства полноты отдельно ужесточать NOT NULL/PK/unique constraints.
10. Удалять legacy path отдельным изменением после backup/restore rehearsal.

Никакая миграция не запускается автоматически при импорте модулей или старте production worker.

## 11. Контрактные и конкурентные тесты

Минимальные группы:
- state machine и запрещённые переходы;
- idempotency same ID/same fingerprint и conflict для другого payload;
- один active/opening/closing generation на пользователя;
- exact context isolation между пользователями и поколениями;
- close vs write interleavings в обоих порядках;
- stale FSM/callback после revoke и повторного согласия;
- reminder claim vs close, in-flight/unknown send outcome;
- AI provider in-flight, post-provider settlement и delivery fence;
- SQLite lock contention и rollback;
- PostgreSQL row lock, deadlock/serialization failure и rollback;
- crash после каждого шага close saga;
- повторный restore replay;
- backfill interruption/restart и ambiguity quarantine;
- payment event не переносит entitlement/product data в новое поколение.

Concurrency tests используют barriers/events, а не sleep. Проверяется состояние всех затронутых таблиц, не только тип исключения. Fake connection tests полезны для SQL contract, но не доказывают совместимость реальной PostgreSQL.

## 12. Решения, блокирующие destructive activation

| Решение | Текущее состояние | Что нужно до включения |
|---|---|---|
| Независимый deletion ledger provider/region | не выбран | владелец утверждает провайдера, регион, SLA, failure domain |
| HMAC/integrity key custody и rotation | не утверждено | отдельное защищённое хранилище, backup/recovery, key version policy |
| Consent evidence lifecycle | не утверждено полностью | модель доказательства, версии, отзыв, retention и legal review |
| Payment retention и pending checkout | открыто | политика старых checkout, subscriptions, payment journals и recovery |
| Reminder in-flight send semantics | открыто | durable lease/claim protocol и честное поведение при unknown HTTP result |
| AI in-flight cost/data handling | открыто | post-provider policy, reconciliation и retention |
| Backup/restore deletion replay | не реализовано/не проверено | независимый backup, replay до старта workers, доказанный restore test |
| SQLite/PostgreSQL schema parity | только статические материалы | реальные read-only profiles и integration tests |
| Legacy data mapping | не выполнен на live/test copies | безопасная классификация и backfill rehearsal |
| Production activation | запрещено без отдельного approval | письменное разрешение после Go/No-Go |

## 13. Границы текущей работы

Текущее состояние после подготовки G0:
- добавлен чистый модуль `generation_models.py` (без SQL, сети и файловых побочных эффектов);
- добавлен `tests/test_generation_models.py` с проверками неизменяемого context, валидации identity/timezone, допустимых/запрещённых переходов и стабильности operation fingerprint;
- тесты не запускались в соответствии с действующим ограничением до 01.01.2027;
- DDL и миграции не менялись; GitHub Actions не запускались;
- базы данных не подключались и не профилировались;
- production, Infrlo, Neon и секреты не изменялись/не читались;
- PR и merge workflow не изменялись.

Пакеты G0 и G1 подготовлены: `generation_models.py`, `generation_repository.py`, `tests/test_generation_models.py`, `tests/test_generation_repository.py`. Тесты не запускались. Следующий пакет — G2: SQLite adapter, но до разрешённого окна пока допустимы только статическая подготовка и тестовый дизайн; реальные SQLite/PostgreSQL adapters, миграции и integration tests остаются за отдельными gates. Перед G8/G9 обязательны решения из раздела 12.


## G3 status — PostgreSQL adapter design

PostgreSQL-specific contract is documented in `docs/generation-postgres-adapter-design.md`. It uses a persistent per-user mutex row because a generation row cannot be locked before the first generation exists. All mutations follow the same lock order: user mutex → generation row → operation intent. The adapter is not implemented or connected; Neon remains untouched.


## G4 status — Coordinator

The coordinator contract is documented in `docs/generation-coordinator-design.md`. It defines explicit-consent generation creation, immutable context capture, exact-context checks, durable close fencing, external-step reconciliation, generation-scoped cleanup and no automatic data carry-forward. It is not implemented or wired into handlers/workers.


## G5 status — Durable operation journal and recovery

The G5 contract is documented in `docs/generation-operation-journal-recovery-design.md`. It refines immutable operation/step identity, step state transitions, lease/fencing, dependency graph, bounded cleanup checkpoints, notification outbox, crash-window recovery, startup gates, operator audit and metrics. It is design-only: no journal tables, worker, outbox, DDL or runtime wiring exists.


## G6 status — product integration mapping

Создана `docs/generation-g6-product-integration-map.md` (23.12.2026). Статически описаны G6A–G6G: диагностический/profile path, планы и задачи, reminder queue и внешняя отправка, paid financial wizards, AI provider/settlement/delivery, consent lifecycle/payment boundary, startup/recovery/backup replay. Добавлены package dependencies, acceptance invariants и решения, блокирующие destructive activation.

Статус: design/mapping only. Никакие runtime Python-файлы, DDL, migrations, БД или окружения не менялись. Tests/Actions не запускались. Generation fence не включён; production activation не разрешена.


## G7 status — test traceability

Создана `docs/generation-g7-test-coverage-matrix.md`. Зафиксированы 184 объявленные test functions в пяти проверенных файлах, разделены существующие инварианты и недостающие generation-specific adapter, product, concurrency, migration и recovery tests. Сформирована последовательность будущего выполнения после разрешённого окна.

Статус: статический анализ тестовых исходников. Tests/Actions не запускались; наличие теста не считается доказательством его прохождения. Ветка и PR workflow не менялись.


## G8 status — migration safety specification

Создана `docs/generation-g8-migration-safety-spec.md`. Спецификация задаёт gates M0–M6: фиксация исходников; read-only профиль отдельной тестовой копии; expand-only schema; deterministic legacy mapping/backfill и quarantine; dual-read validation; key/constraint cutover; rollback rehearsal и deletion replay.

Отдельно закреплены backend-specific различия SQLite/PostgreSQL, границы PRODUCT/CONSENT_EVIDENCE/PAYMENT/OPERATIONAL, независимый глобальный AI spend, release evidence pack и нерешённые решения владельца. G8 design-only: live DB не профилировались, DDL/backfill/cutover не выполнялись, runtime tests и Actions не запускались. Production activation не разрешена.


## G9 status — implementation readiness register

Создан `docs/generation-g9-implementation-readiness.md`. Сведены статусы G0–G8, независимые безопасные задачи, блокирующие owner decisions D-01–D-10, пять implementation tracks (pure core, adapters, journal/coordinator, product integration, migration/release evidence), acceptance criteria и общий NO-GO register.

G9 — статический readiness audit. Он не подтверждает runtime readiness и не разрешает DB access, DDL, migration, production activation, tests или Actions. Следующий пакет G10 — закрытие function-to-table/context-fence inventory на уровне всех storage functions, handlers, FSM transitions и workers.


## G10 status — function-to-table/context-fence inventory

Создан `docs/generation-g10-function-table-fence-inventory.md` (commit `1393975d630e0846d0ce908c79a359a71a91e660`, blob SHA `ba76ff6bdbee1670054c6e04a3df2ffb24826d5d`). В двух storage-модулях перечислены все 119 объявлений функций: 17 в `storage.py` и 102 в `commercial_storage.py`; записаны прямые SQL table references и предварительные классы PRODUCT/CONSENT_EVIDENCE/PAYMENT/OPERATIONAL/MIXED. Проверены основные handler/FSM/worker/startup поверхности в bot.py, commercial.py и main.py.

Критические gaps подтверждены source-level: generation context не передаётся существующим storage APIs; reminder due queue не несёт generation_id; paid FSM не привязан к immutable generation; AI user quota смешана с service-level spend design; consent projections mutable; revoke/delete не используют coordinator/deletion ledger; payment lock остаётся отдельной concurrency boundary. Это declaration-level inventory двух storage-файлов, не полный repo call graph. SQL извлечение статическое. Tests/Actions/runtime/DB не запускались.


## G11 status — machine-readable source coverage contract

Созданы `docs/generation-function-table-manifest.json`, `tools/generation_manifest.py`, `tests/test_generation_manifest.py` и `docs/generation-g11-source-coverage-contract.md`. Manifest перечисляет 119 module-level функций в `storage.py` и `commercial_storage.py` (17 + 102), с классом данных и прямыми SQL references. Pure AST validator проверяет новые/устаревшие функции, допустимую классификацию и форму table list, не импортирует приложение и не открывает БД. Добавлены шесть синтетических pytest fixtures. Код и тесты не запускались; G11 означает подготовленную автоматическую проверку, а не подтверждённый runtime pass. Manifest пока не покрывает методы классов, все handlers/workers и полный transitive SQL graph.


## G12 status — full callsite and generation-context propagation map

Создана `docs/generation-g12-full-callsite-context-propagation-map.md` (commit `6a8e8447f7d82156313ebdeffd781dfa6b9f44fe`). Повторно сверены source SHA `storage.py`, `commercial_storage.py`, `bot.py`, `commercial.py`, `main.py`, `diagnostic.py`; сопоставлены прямые storage imports/calls, handler/FSM registrations и startup/worker wiring.

На snapshot найдены 156 прямых вызовов импортированных storage API в вызывающих модулях: 19 `bot.py`, 135 `commercial.py`, 2 `main.py`. Карта связывает их с diagnostic/profile, consent/revoke/delete, expenses/debt/savings, plan/tasks, reminders/Telegram send, AI provider/settlement/delivery, payment bounded context и startup/recovery.

G12 уточняет scenario capture points и immutable ctx propagation, exact storage fences, reminder/AI durable envelopes, close saga и отдельную payment boundary. Это статический callsite map, а не исчерпывающий transitive call graph: class methods, динамические вызовы и полный SQL graph не доказаны. Runtime fence не внедрён. Tests/Actions/DB/DDL/migrations не запускались; production, Infrlo, Neon, secrets и PR workflow не изменялись. Следующий безопасный пакет — machine-readable caller manifest/static coverage checker и затем pure core implementation, не меняющая внешние среды.


## G13 status — machine-readable caller coverage

Созданы `docs/generation-callsite-manifest.json` (140 caller/API rows; 156 direct calls), `tools/generation_callsite_manifest.py` (pure Python AST validator) и `tests/test_generation_callsite_manifest.py` (6 synthetic contract tests). Manifest covers direct calls to imported module-level functions from `storage.py` and `commercial_storage.py` in `bot.py`, `commercial.py`, `main.py`; it records source blob SHAs, caller function, API, and call count.

Validator compares the exact caller/API/count inventory and catches new, stale or changed direct callsites. It parses source without importing application modules or connecting to DB. Baseline is structural only; it does not prove transitive calls, dynamic SQL, class-method coverage outside the selected caller files, or generation fences. Tests were not run. Next step: expand coverage to callback/middleware/worker side effects and then begin pure coordinator/core implementation under existing safety gates.


## G14 status — external side-effect and event-boundary audit

Созданы:
- `docs/generation-g14-external-side-effect-audit.md`;
- `docs/generation-external-side-effect-manifest.json` (16 reviewed high-risk side-effect/event boundaries).

Проверены exact Telegram Stars invoice/pre-checkout/history/cancel/refund paths, account-delete cancellation, reminder sends, AI handler/provider boundary, incoming successful-payment and subscription-update events. Выявлено, что `ask_ai` creates a durable request ID but does not pass it to `answer_financial_question`; adapter call to `client.chat.completions.create` has no request correlation/idempotency key. Reminder send path has a race between final consent/due checks and Telegram HTTP; queue currently lacks durable generation-bound send envelope. Sensitive Telegram outputs (diagnostic/history, plans, expense/debt/savings, AI) need a final generation delivery fence.

Payment remains a separate bounded context with exact charge IDs and independent locks. No generation lock may be held across network I/O. Incoming payment/subscription events must be durably deduplicated before transitions. Static audit only; no runtime, tests, Actions, DB, DDL, provider/Telegram API, production or deployment executed.


## G15 status — pure external-operation lifecycle core

Добавлен `external_operation.py` (final blob SHA `1564d988c7bf50d82578eb39a987162db97f234c`) и `tests/test_external_operation.py` (14 test functions; blob SHA `17c9cdb3448324bdcb8b24435149860df4bae174`). Pure core defines immutable operation envelope/record, PRODUCT/PAYMENT/OPERATIONAL domain separation, state machine, lease token, monotonically increasing fencing version, expiry validation, and explicit reconciliation of UNKNOWN/NEEDS_REVIEW only with verified evidence. PRODUCT operations require user+generation; PAYMENT rejects product generation; stale leases cannot start/finalize; UNKNOWN cannot be auto-claimed. Additional invariant rejects partial lease fields and lease fields on non-leased states.

No DB adapter, durable journal, lock, Telegram/AI integration or runtime handler has been changed. Source and tests were fetched back from GitHub and inspected; tests/Actions were not run. No DB/DDL/migration/provider/Telegram/production/deployment action.


### G15 hardening addendum

G15 core дополнен `expire_external_operation_lease`: истёкшая lease в CLAIMED/RUNNING переводит запись в UNKNOWN, а не в retryable_failure. UNKNOWN не может быть автоматически reclaimed; только verified reconciliation может подтвердить SUCCEEDED либо RETRYABLE_FAILURE. Отмена допускается лишь для PREPARED/confirmed RETRYABLE_FAILURE. Lease invariants запрещают частично заполненные token/expiry и lease-поля вне CLAIMED/RUNNING. Финальные readback SHAs: source `1802e26b59802a3f02729f3166a5a8fcf625c2e8`, tests `a9f95f5c5a89eb74a88e0fe55c1102e3fee179d4`, 17 test functions. Tests not run.


## G16 status — external-operation persistence contracts

Добавлен `external_operation_repository.py` (backend-neutral Repository/UoW Protocols, immutable Lease/Audit/Notification DTOs, bounded scan validation) и `tests/test_external_operation_repository.py` (9 pure DTO/validation test functions). Спецификация: `docs/generation-g16-external-operation-persistence-contract.md`.

Контракт требует атомарности: operation insert + creation audit; claim + audit; каждый status CAS + audit; expired lease → UNKNOWN + audit; reconciliation + audit; business completion + outbox. State-changing methods require audit event argument. PRODUCT lock order: lifecycle mutex → generation → operation → product rows → audit/outbox. PAYMENT remains on separate payment lock and cannot carry generation_id. No network I/O inside UoW. Low-entropy identifiers must use versioned HMAC/random opaque references, not unsalted SHA-256. SQLite/PostgreSQL adapters remain unimplemented; runtime/tests/Actions/DB not run.


## G17 status — external-operation coordinator

Создан `external_operation_coordinator.py`: injected Repository, aware clock, ID factory and lease duration; prepare/claim/mark-running/finish/expire/reconcile. PRODUCT требует immutable UserDataContext и lifecycle lock; default generation state ACTIVE, CLOSING разрешается только явным `allow_closing=True` для close saga. PAYMENT получает отдельный payment lock и отвергает generation context. Scoped OPERATIONAL требует совпадающий context; global OPERATIONAL не получает product lock. Все переходы передают audit event в тот же UoW. Добавлено 9 synthetic tests. См. `docs/generation-g17-external-operation-coordinator.md`. Runtime/DB/Actions not run; adapters and app integrations absent.


## G18 status — AI and reminder integration map

Статически повторно изучены `commercial.py`, `commercial_storage.py`, `ai_assistant.py`, `main.py` и G14 side-effect audit. Создан `docs/generation-g18-ai-reminder-integration-map.md`. Подтверждено: AI reservation request_id локален и не передаётся provider adapter; timeout сохраняет резерв для reconciliation; до provider/ответа нужны generation fences. Reminder queues возвращают user_id/task_id без generation identity; pre-send checks не атомарны с revoke/close; D-06 определяет политику уже авторизованного in-flight Telegram send. Документ описывает target contracts/tests, код не менялся, runtime/Actions/DB/API не запускались.


## G19 status — diagnosis, plans and paid financial flow map

Статически проверены storage.py, bot.py, diagnostic.py, commercial.py и commercial_storage.py. Создан `docs/generation-g19-product-data-integration-map.md`. Карта охватывает profile/progress, diagnostic finalization/snapshots, plans/tasks/calendar/history/adaptive rebalance, reminders, expense report (30-day retention), debt/savings FSM drafts, read paths and Telegram delivery fences. Подтверждена user_id-only ownership и отсутствие immutable context в FSM/storage API. Зафиксирован порядок composite-key migration, legacy mapping/quarantine, context propagation and final delivery fence. Runtime/Actions/DB не запускались.


## G20 — dependency-ordered implementation register

Created `docs/generation-g20-dependency-ordered-implementation-register.md`, consolidating G0–G19 into Phases A–F: pure contracts; SQLite/PostgreSQL adapters; durable journal/recovery; generation-aware product data; AI/reminder boundaries; legal/operational/release proof. Safe pre-DB work and blocked actions are separated. D-01–D-10 remain explicit owner decisions; no default choices assumed. PR #8 remains open Draft. Runtime tests/Actions/DB/API/production unchanged.


## G21 — unified external-operation contract harness

Добавлен `external_operation_contract_fakes.py`: in-memory UoW с rollback snapshot, audit consistency, state transitions, lease/fencing, bounded scans and notification uniqueness. Добавлено 6 synthetic tests в `tests/test_external_operation_contract_harness.py`. Покрыты prepare/claim/run/finish audit chain, rollback при несовпадающем audit, stale fencing, исключение UNKNOWN из due queue, разделение PAYMENT lock и bounded deterministic scan. Fake не доказывает SQLite/PostgreSQL concurrency. Тесты не запускались. Спецификация: `docs/generation-g21-unified-contract-harness.md`.


## G22 — conservative legacy mapping/quarantine classifier

Добавлен pure module `legacy_generation_migration.py` и 9 synthetic test functions. PRODUCT rows map only with explicit verified owner→generation mapping, consent-evidence reference and approved table allowlist. Missing/unverified/mismatched mapping and unapproved/MIXED rows quarantine. PAYMENT/OPERATIONAL and CONSENT_EVIDENCE remain separate bounded contexts. No active-generation inference. Это safety guard, не закрытие D-07: owner policy remains open. No DB reads/writes, profiling, migration or tests executed. Details: `docs/generation-g22-legacy-mapping-quarantine.md`.


## G23 — deterministic legacy migration batch planner

Добавлен `legacy_migration_batch_planner.py` и 11 synthetic test functions. Planner проверяет полноту manifest coverage, отсутствующие/лишние таблицы, наличие parent profiles, циклы зависимостей, parent-first deterministic order, сверку mapped/quarantined/separate с row_count и включение orphan rows в quarantine. PAYMENT/OPERATIONAL/CONSENT_EVIDENCE остаются отдельными; MIXED quarantine. No DB profile/backfill; D-07/D-08 open. См. `docs/generation-g23-legacy-migration-batch-planner.md`.


## G24 — table ownership coverage gap report

Сопоставлен G11 manifest (119 функций storage.py/commercial_storage.py, 26 distinct table names) с G19 product map. Добавлены `docs/generation-g24-table-coverage-gap-report.md/.json`. Выявлено, что function classifications нельзя переносить на таблицы: action_tasks/task_reminders/user_reminders пересекают PAYMENT/PRODUCT из-за классификации schema initializer; ai_usage и subscriptions имеют смешанные метки; ai_requests/reconciliation mixed. Generation registry/journal/audit/outbox/deletion ledger/consent evidence отсутствуют в текущем manifest. Требуется отдельный authoritative table-level ownership manifest до DDL/backfill. No DB/schema/tests/Actions.


## G25 — provisional table-level ownership manifest

Создано `docs/generation-g25-table-ownership-manifest.json/.md`: 34 logical table entries (26 current manifest tables + 8 proposed Generation Foundation tables), each with one proposed owner class, approval status, key strategy and migration action. PRODUCT task/reminder tables separated from PAYMENT despite initializer function labels; subscriptions remains PAYMENT source; AI request/usage tables remain MIXED_QUARANTINE; consent projections remain separate evidence scope. Это provisional proposal, не owner-approved DDL. D-01–D-10 gates remain. No schema/DB/tests/Actions.


## G26 — table ownership manifest validator

Добавлен pure validator `tools/generation_table_ownership_validator.py` и 9 synthetic tests. Он проверяет полноту покрытия function→table refs, дубли/пропуски, количество source functions, допустимые новые foundation tables, предупреждает о пересекающихся function labels и запрещает включать MIXED_QUARANTINE/PAYMENT в product backfill. Validator и тесты не запускались; физическая схема и ownership не подтверждены. Документ: `docs/generation-g26-table-ownership-validator.md`.


## G27 — cross-manifest migration scope validator

Добавлен `tools/generation_migration_scope_validator.py` и 11 synthetic tests. Валидатор сверяет owner class table manifest с типом batch input, требует зарегистрированный OPERATIONAL generation parent и явную parent dependency для PRODUCT rows, не допускает mapping unapproved tables, запрещает product backfill PAYMENT/OPERATIONAL/CONSENT_EVIDENCE и требует quarantine для MIXED. Tests not run; G25 provisional, D-07/D-08 open. См. `docs/generation-g27-migration-scope-validator.md`.


## G28 — release evidence checklist

Создан `docs/generation-g28-release-evidence-checklist.md`: единые уровни доказательств DESIGN/STATIC/SYNTHETIC/ISOLATED_DB/INTEGRATION/OWNER_APPROVED/RELEASE_VERIFIED, gate matrix по adapters, journal, table ownership, legacy migration, consent, keys, deletion ledger, product isolation, AI/reminders, payments, restore, legal и operations. Явно фиксирует NO-GO до закрытия обязательных evidence и D-01–D-10. Ни один тест не запускался; production/DB/Actions/API не затрагивались.


## G29–G30 — two-journal boundary and adapter acceptance

G29 reconciled G2/G5/G16: `generation_operation_intents` is superseded by canonical `generation_operations` for lifecycle saga; generic provider side effects use separate `external_operations`, `external_operation_audit`, `external_operation_notifications` because PAYMENT has no product generation_id and separate lock. G2 SQLite design updated to canonical lifecycle name. G25 table ownership manifest expanded to 37 entries. G30 adds separate SQLite/PostgreSQL adapter acceptance matrix and records model/schema blockers before adapter coding. No DDL/adapters/DB/tests/Actions.
