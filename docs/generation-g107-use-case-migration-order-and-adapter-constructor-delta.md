# G107 — порядок переноса пользовательских сценариев и delta конструкторов адаптеров

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC DESIGN / NO SOURCE IMPLEMENTATION / NO RUNTIME PROOF  
**Основа:** G54, G98–G106 и повторное чтение актуальных исходников ветки.

## 1. Цель и границы

G107 превращает архитектурные выводы G105–G106 в конкретный порядок переноса use cases, определяет минимальную delta конструкторов адаптеров и фиксирует условия выбора первого вертикального среза.

Это только проектный документ. Он:
- не меняет Python-модули и существующие Protocols;
- не создаёт transaction manager или адаптеры;
- не меняет схему и данные;
- не запускает тесты, компиляцию, GitHub Actions, БД или production;
- не закрывает G54 caller rows и не объявляет SQLite/PostgreSQL parity доказанной;
- не трактует «Продолжай» как одобрение G34 или D-01–D-10.

## 2. Повторно проверенная база исходников

Файлы повторно получены из указанной ветки; SHA ниже — точные blob SHA на момент G107.

| Файл | Blob SHA | Фактическая роль |
|---|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | пользовательские handlers; импортирует storage и commercial_storage |
| `commercial.py` | `09f496b1bf98b6ab05451ef1773a2513f8d98253` | платные сценарии, платежи, reminders, AI |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | вызывает `init_db()`, подключает routers и workers |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | базовый профиль и диагностический progress |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | snapshots, plans/tasks, consent, subscriptions, payment, AI и reminders |
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` | generation UoW и отдельная factory |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | product DTO/UoW Protocols и отдельные factories |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | reminder queue/lease/gateway contracts |
| `external_operation_repository.py` | `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0` | отдельный UoW для operation/audit/outbox |
| `external_operation_coordinator.py` | `6cfc0eb0027c28ee43996a2698cce61a9c0679f0` | coordinator сам открывает UoW своего repository |
| `application_ports.py` | создан в G103-разрешённом объёме | Clock и OperationalReadModel Protocols |
| `readiness_contracts.py` | создан в G103-разрешённом объёме | per-context readiness contracts |

Повторное чтение подтвердило, что `main.py` вызывает `init_db()` до запуска polling/workers. Наличие этого вызова не означает, что миграции уже вынесены в отдельный контролируемый migration runner.

## 3. Текущее состояние API и реальных callers

### 3.1 Разрыв между contracts и runtime

- `GenerationRepository.unit_of_work()` создаёт собственный Generation UoW.
- `ProductRepository.unit_of_work(context, write=False)` создаёт собственный Product UoW.
- У `ProductPlanRepository`, `ExpenseBreakdownRepository` и `ReminderSettingsRepository` также отдельные factories.
- `ExternalOperationRepository.unit_of_work()` создаёт собственный ExternalOperation UoW.
- `ExternalOperationCoordinator` открывает `self._repository.unit_of_work(write=True)` внутри собственных методов.
- `ReminderQueueRepository` не предоставляет общей transaction factory; его gateway обязан вызываться вне DB transaction.
- В публичных constructor/factory signatures нет доказанного способа передать один transaction-bound resource нескольким repository adapters.

Следовательно, последовательное открытие этих factories не обеспечивает атомарность между доменами. Вложение одной factory в другую запрещено.

### 3.2 Трассировка первого кандидата

Самый узкий пригодный для пилотирования продуктовый сценарий — чтение истории финансовых снимков:

- handler: `bot.py::cmd_financial_history`, строки 633–690; текущая проверка privacy consent выполняется перед чтением;
- точка чтения: `get_financial_snapshots(user_id, limit=12)` из `commercial_storage.py`;
- SQL ограничивает выборку `WHERE user_id=?`, сортирует по `recorded_at DESC` и применяет bounded limit;
- соответствующий целевой метод уже есть в `ProductUnitOfWork.list_snapshots(limit=12)`;
- целевой `FinancialSnapshot` DTO включает snapshot identity, timestamp, суммы, debt ratio, reserve и risk level;
- текущий runtime handler использует bare Telegram `user_id`, а не immutable `UserDataContext`;
- consent check и product read сейчас вызываются раздельно; атомарность их проверки не доказана.

Это предпочтительный **первый кандидат на вертикальный срез**, потому что он read-only, имеет ясный пользовательский результат и не требует в первом шаге платежных, AI, reminder или external-operation side effects. Но начинать его реализацию можно только после решения D-03 о связи consent evidence с generation и после утверждения точного правила захвата/передачи immutable context. До этого кандидат остаётся DESIGN-ONLY, а не разрешённой реализацией.

### 3.3 Более сложные сценарии не являются первым срезом

- Диагностическая финализация вызывается из `bot.py` и реализована как `commercial_storage.finalize_diagnostic`; она одновременно обновляет профиль, удаляет progress, пишет snapshot, архивирует прежние задачи, создаёт задачи/reminders, revision и diagnostic link. Это write use case с несколькими lifecycle/product инвариантами; переносить его первым до доказательства composed UoW рискованно.
- Планирование/перенос/выполнение задач включает generation fence, consent и product state; для schedule updates требуется атомарность задачи, reminder schedule и event.
- Payment, refund и subscription recovery остаются отдельным payment context и не должны затягиваться в Product UoW.
- AI reserve/settle требует G41/G42 global accounting и отдельной request lifecycle; до закрытия этих контрактов AI callers остаются в карантине.
- Reminder delivery требует короткую DB authorization transaction, Telegram send вне транзакции и exact receipt/reconciliation после отправки.

## 4. Порядок переноса use cases

Порядок ниже — рекомендуемая последовательность разработки после закрытия owner gates. Он не означает, что перечисленные действия уже выполнены.

| Этап | Сценарий / bounded context | Причина порядка | Ключевые блокирующие условия |
|---|---|---|---|
| 0 | S0: connection/transaction manager, readiness, Clock и migration separation | без этого нельзя доказать единый transaction owner и безопасный startup | D-10/прочие связанные решения, aggregate readiness contract, migration approval |
| 1 | C1 + Product read-only: `/financial_history` | самый узкий пользовательский срез; read-only; проверяет context capture, consent gate и adapter ownership | D-03; immutable context capture; consent/product read semantics |
| 2 | Product read-only: plan history/calendar/progress queries | повторно использует Product context и adapter; расширяет чтение без новых side effects | D-03 и D-06, exact query semantics, entitlement policy |
| 3 | Product writes: task completion/reschedule/reminder settings | вводит CAS и локальные связанные изменения после доказанного read path | lifecycle mutex; composed UoW; reminder queue coupling; D-06 |
| 4 | Product diagnostic finalization | критический end-to-end write сценарий с profile/progress/snapshot/plan/tasks/reminders/link | idempotency, exact context, generation + consent + product + receipt in one transaction; parity |
| 5 | C1 consent evidence and lifecycle coordination | внедряет append-only evidence and revoke/close ordering; должно быть согласовано до массового перевода всех callers | D-03, G34, lifecycle journal/deletion ledger decisions |
| 6 | Reminder queue authorization/delivery/reconciliation | требует доказанного transaction split around external Telegram send | D-06; lease fencing; UNKNOWN/reconciliation |
| 7 | PAY1 payment intent/event/entitlement/refund/recovery | отдельный payment owner/mutex; не смешивать с product generation | D-01, D-04 and relevant payment owner decisions; payment parity |
| 8 | AI1 request/accounting/provider settlement | глобальный spend accounting, per-user quota, consent and external operation | D-02, D-05, D-08, D-09 and G41/G42/G44 approvals |
| 9 | OPS1-C account close/delete and cross-context cleanup | наиболее сложная saga с payment cancellation, consent revoke, generation close, deletion ledger and replay | G34, D-03 and lifecycle/deletion owner approvals |

Нельзя перескакивать этап только ради календарного срока. Этапы 1–4 образуют продуктовый путь; этапы C1/PAY1/AI1/OPS1 остаются самостоятельными границами и должны быть закрыты до соответствующих коммерческих функций.

## 5. Delta конструкторов и владения транзакцией

### 5.1 Целевая схема

Infrastructure transaction manager — единственный владелец connection, transaction, commit и rollback. Application coordinator выбирает purpose и порядок действий. Repository adapter получает уже открытый transaction-bound resource и не открывает собственную connection.

Логическая форма, не готовый код:

```python
with transaction_manager.unit_of_work(
    purpose=TransactionPurpose.PRODUCT_READ,
    context=user_context,
) as composed:
    consent = composed.require_consent()
    product = composed.require_product()
    # обе capability view привязаны к одному transaction identity
```

Конкретные purpose names и participant matrix должны быть окончательно согласованы в отдельном implementation contract; пример выше иллюстрирует ownership boundary, а не разрешение на добавление API.

### 5.2 Constructor delta для infrastructure adapters

| Текущая форма | Целевая форма для composed scope |
|---|---|
| Adapter/repository хранит connection factory и сам открывает UoW | Transaction-bound adapter создаётся внутри manager из уже открытой connection/transaction |
| `Repository.unit_of_work(...)` открывает отдельный scope | Внутренний adapter constructor принимает transaction-bound resource + immutable context + read/write mode |
| Domain UoW может владеть commit/rollback на своей factory boundary | Commit/rollback принадлежат только transaction manager; domain UoW view не имеет таких методов |
| Несколько adapters могут независимо открывать scopes | Все views одного composed scope должны иметь одинаковый transaction identity |
| Coordinator вызывает repository factory изнутри use case | Coordinator получает purpose-specific Composed UoW от manager и запрашивает нужные capabilities |

Правила реализации:
1. Не передавать raw connection в handlers, domain DTO или внешние gateways.
2. Не позволять transaction-bound adapter закрывать connection, commit или rollback.
3. Проверять, что все capabilities внутри одного composed scope используют тот же transaction identity.
4. Запрещать nested UoW и неявное join; попытка открытия второго scope внутри активного composed scope должна завершаться typed error.
5. Context ownership проверять до каждой чувствительной операции: exact user_id + generation_id + generation_no + consent_version; не разрешать silently recapture current generation.
6. Read-only mode должен запрещать все write methods на уровне adapter/UoW.
7. Payment capability должна использовать отдельный PaymentContext/payment mutex; по умолчанию не выдавать её Product purpose.
8. Внешние Telegram/AI/provider вызовы выполняются только после выхода из DB transaction.
9. SQLite и PostgreSQL adapters должны иметь одинаковые observable semantics для rowcount/CAS, rollback, idempotency, uniqueness, lock ordering и stale-context rejection.

### 5.3 Совместимость старых factories

Существующие `unit_of_work()` Protocol methods нельзя немедленно удалять: пока callers не перенесены, это сломает старые пути. Предлагаемый порядок:

1. Ввести transaction-bound constructors в infrastructure, не меняя публичные callers.
2. Подключить их к единому transaction manager и зафиксировать, что они не открывают connection.
3. Перевести первый approved vertical slice на manager.
4. Оставить старые public factories только как compatibility facade для single-domain сценариев; внутри они делегируют тому же manager.
5. При активном composed scope старые factories не должны открывать независимую транзакцию; отклонять nested use.
6. По мере переноса каждого caller row отмечать его миграционный статус и evidence.
7. Удалять legacy factory только после нулевого инвентаря callers, contract parity и отдельного owner approval.

Никакая старая factory не должна «притворяться» частью внешней транзакции без общей connection identity.

## 6. Failure, rollback и parity contract

Обязательные будущие acceptance checks:

- ошибка до открытия транзакции → fail closed, никаких side effects;
- ошибка внутри одного composed scope → rollback всех локальных participants;
- исключение после записи одного participant, но до второго → ни одна запись не должна остаться committed;
- nested scope → typed rejection, не silent join и не вторая connection;
- stale/closed generation или несовпадающий context → отказ до чтения/изменения чужих данных;
- CAS rowcount не равен ожидаемому → конфликт, rollback;
- повтор одного idempotency key + тот же fingerprint → прежний результат без дублирования;
- тот же key + другой fingerprint → conflict;
- read-only scope + write attempt → отказ;
- PostgreSQL deadlock/serialization и SQLite busy → typed retryable local transaction error; повтор допустим только при стабильном operation ID и отсутствии внешнего side effect;
- Telegram/provider timeout → durable UNKNOWN/reconciliation, а не retry всей DB transaction;
- network gateway никогда не вызывается при активной DB transaction.

SQLite/PostgreSQL parity должна сравнивать не только возвращаемые DTO, но и фактические committed rows, rollback, affected-row counts, constraints, lock/CAS behavior, ordering и idempotency. Тесты должны работать на отдельной test DB/fixture; production и production branch не используются.

## 7. Owner approval boundaries

До реализации соответствующих частей требуются явные решения владельца:
- G34 — lifecycle state machine/procedure registry;
- D-03 — generation binding и семантика consent evidence;
- D-06 — reminder delivery/authorization policy;
- D-01/D-04 и остальные payment decisions — точная модель payment ownership, entitlement и refund/recovery;
- D-02/D-05/D-08/D-09 — AI request/global accounting/consent/external side effects;
- D-10 и связанные operational decisions — readiness, migration/startup gates.

G107 не выбирает значения этих решений и не считает их одобренными. Создание новых source modules, изменение существующих Protocols/constructors, caller migration, schema/migrations, runtime tests, Actions и production work требуют своих разрешений в соответствии с действующими ограничениями.

## 8. Результат и следующий этап

G107 фиксирует:
- повторно проверенную source baseline;
- первый предпочтительный, но пока заблокированный owner gates, read-only vertical slice — `/financial_history`;
- порядок переноса от S0 и C1/Product read path к product writes, diagnostic finalization, reminders, payments, AI и lifecycle;
- минимальную constructor delta и правила совместимости старых UoW factories;
- acceptance requirements для rollback и SQLite/PostgreSQL parity.

**Следующий этап G108:** подготовить точный row-level caller closure packet для выбранного первого среза: от G54 API row IDs и handler entry до SQL predicates, DTO mapping, consent/context evidence, exact acceptance tests и конкретных adapter methods. G108 должен завершиться явным списком решений/разрешений, которые необходимы до source implementation. Пока эти gates не закрыты, G107 не даёт основания менять код первого среза.

**Состояние:** DESIGN COMPLETE FOR G107; IMPLEMENTATION NOT STARTED; CALLER ROWS NOT CLOSED; RUNTIME/DB/PARITY NOT PROVEN.
