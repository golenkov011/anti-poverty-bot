# G105 — Аудит композиции транзакций и границ Unit of Work

**Дата:** 2026-12-23  
**Ветка:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Статус:** STATIC SOURCE AUDIT / NO SOURCE PATCH  
**Цель:** сопоставить реально существующие repository Protocols и coordinator с правилами композиции G91/G92 и capability matrix G102.

## 1. Границы проверки

Проверены только чтением исходников GitHub на указанной ветке. Не выполнялись импорт/исполнение модулей, compile, тесты, GitHub Actions, SQL, миграции, подключение к БД, Telegram/provider вызовы, production/deployment или PR workflow.

Отдельно проверено наличие `transaction_uow.py`: файл на этой ветке отсутствует (GitHub Contents API вернул 404). Это не доказывает отсутствия любой иной реализации transaction manager в проекте, но общего composed-UoW модуля с таким именем сейчас нет.

## 2. Снимок исходников

| Файл | Blob SHA |
|---|---|
| `generation_repository.py` | `65d1228e717fc8f022f6c6a636aa6e601a45f9fc` |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` |
| `external_operation_repository.py` | `8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0` |
| `external_operation_coordinator.py` | `6cfc0eb0027c28ee43996a2698cce61a9c0679f0` |
| `reminder_repository.py` | `f32e4bdf562262ff705390bd94c5e53ce21717ab` |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` |

SHA — зафиксированный снимок чтения. Перед любым source change исходники необходимо повторно получить и сверить.

## 3. Фактически существующие транзакционные контракты

### 3.1 Generation

`GenerationRepository.unit_of_work(write=False)` возвращает `GenerationUnitOfWork`. Контракт описывает одну транзакцию, commit при чистом выходе и rollback при исключении. Запрещены самостоятельный commit и второе соединение внутри методов.

Generation UoW покрывает блокировку/чтение поколения, CAS переходы, операции идемпотентности и bounded recovery list. Фабрика не принимает внешний transaction handle или purpose/capability set.

### 3.2 Product

`ProductRepository.unit_of_work(context, write=False)` возвращает `ProductUnitOfWork`, привязанный к неизменяемому `UserDataContext`. Контракт требует одну транзакцию, отсутствие независимого commit/второго соединения, проверку exact generation/context и атомарную финализацию диагностики.

Отдельные фабрики существуют у `ProductPlanRepository`, `ExpenseBreakdownRepository` и `ReminderSettingsRepository`. Их сигнатуры также самостоятельно открывают собственный UoW по context. Общий transaction manager или общий connection handle в публичных Protocol signatures не выражен.

### 3.3 External operations

`ExternalOperationRepository.unit_of_work(write=False)` независимо выдаёт `ExternalOperationUnitOfWork`. В нём определены product lifecycle lock, отдельный payment lock, операции, audit и notification outbox. Документация контракта требует одной транзакции для локальных изменений и исключает сетевые вызовы.

`ExternalOperationCoordinator` принимает один `ExternalOperationRepository` и в своих методах открывает `self._repository.unit_of_work(write=True)`. Вызовы claim/transition/reconcile поэтому явно ограничены UoW этого repository. В публичном конструкторе coordinator нет composed transaction manager и нет инъекции уже открытого UoW.

### 3.4 Reminders

`ReminderQueueRepository` предоставляет claim, authorization, delivery receipt, UNKNOWN и release методы, но не объявляет собственного `unit_of_work()`. Контракт требует, чтобы Telegram send выполнялся через отдельный `ReminderDeliveryGateway` вне DB transaction. Сама граница общей транзакции ReminderQueue + Generation + Consent в этом Protocol не представлена.

### 3.5 Readiness / application ports

`ReadinessRepository` и `OperationalReadModel` — отдельные read-only порты. Их наличие не предоставляет общий transaction scope для write repositories. `GenerationRepository.schema_ready()` и `ExternalOperationRepository.schema_ready()` остаются независимыми boolean checks.

## 4. Главный вывод: локальная атомарность определена, композиция между репозиториями — нет

Текущие Protocols хорошо формулируют правила внутри каждого домена: одна транзакция, один владелец connection, commit/rollback на границе UoW, exact CAS/fencing и запрет внешнего I/O внутри DB transaction.

Но публичные фабрики каждого repository сами создают UoW. В их сигнатурах нет способа передать один transaction-bound resource нескольким repository adapters. Поэтому статически не доказана возможность выполнить, например, Generation + Consent + Product + DiagnosticReceipt в одной физической транзакции; либо Generation + Consent + ReminderQueue в одной транзакции авторизации; либо AI accounting + Generation + Consent + ExternalOperation при резервировании.

Последовательное открытие двух repository UoW не является эквивалентом composed UoW: оно создаёт две транзакционные границы и не даёт общей атомарности. Наличие одинаковых комментариев «one transaction» не решает проблему владения общим connection.

Это архитектурный контрактный пробел, а не утверждение, что конкретные будущие adapters обязательно откроют разные соединения. Конкретных backend adapters в проверенном наборе Protocols нет, поэтому фактическое соединение пока нельзя подтвердить.

## 5. Матрица композиции по сценариям

| Сценарий | Требуемые capabilities по G91/G92/G102 | Текущая видимость в исходниках | Статус |
|---|---|---|---|
| Открытие поколения | Generation + Consent evidence | Generation UoW существует; ConsentRepository отсутствует в проверенном наборе | PARTIAL / NOT COMPOSED |
| Финализация диагностики | Generation + Consent + Product + diagnostic receipt | Product UoW и Generation UoW существуют отдельно | NOT PROVEN ATOMIC |
| Запись плана/задачи | Generation fence + Consent + Product | Product-scoped UoW существует; cross-repository injection не выражен | PARTIAL |
| Reminder authorization | Generation + Consent + entitlement read + ReminderQueue | Reminder queue contract существует; общий UoW не выражен | NOT PROVEN ATOMIC |
| Reminder delivery | короткая authorization transaction → Telegram вне транзакции → exact receipt transaction | Gateway и lease/fence contracts описаны | BOUNDARIES SPECIFIED; ADAPTER UNVERIFIED |
| Payment mutation | Payment + payment operation journal в отдельном payment lock domain | Payment-specific contracts в проверенных файлах отсутствуют; ExternalOperation имеет payment lock scope | NOT IMPLEMENTED/NOT PROVEN |
| AI reserve | Global AI accounting + Generation + Consent + quota/request + ExternalOperation | Protocols разделены; общий transaction handle не выражен | NOT PROVEN ATOMIC |
| AI settle | AI accounting + AI request + ExternalOperation | Отдельные проектные контракты описаны в документации, adapter composition не показана | NOT PROVEN ATOMIC |
| Lifecycle close step | Generation + Consent + lifecycle journal + deletion ledger | Отдельные design docs; source-level composed port не показан | NOT IMPLEMENTED |
| Schema readiness | transaction manager/read-only schema catalog + migration receipts | отдельные per-repository bool checks и per-context readiness contract | PARTIAL |

## 6. Lock order и cross-domain risks

G91/G92/G102 задают не взаимозаменяемые lock domains:
- Product/lifecycle: lifecycle mutex → generation → consent/product scope.
- Payment: отдельный payment mutex → exact payment/chain rows; не смешивать с generation lock без утверждённого use case.
- AI reserve: global AI budget → lifecycle mutex → generation → consent → quota/request → external operation.
- Reminder authorization: lifecycle mutex → generation → consent/entitlement → exact occurrence.
- Reminder finish: exact occurrence lease/fence, без длительного lifecycle lock и без Telegram внутри транзакции.

Текущие отдельные UoW factories не дают единого API, который принудительно применяет эти порядки при композиции нескольких repositories. Риск — не только два соединения, но и разные реализации lock order в разных coordinators. Нельзя исправлять это вложенными UoW или удержанием двух независимых транзакций: это не даёт атомарности и увеличивает риск deadlock.

## 7. Минимальный целевой контракт — пока только рекомендация

Следующий source design должен сначала определить transaction-bound capability composition, а не добавлять ещё одну независимую repository factory.

Минимальные требования к будущему контракту:
1. Один transaction manager создаёт ровно один UoW scope: одна connection, одна transaction, один commit/rollback.
2. Scope создаётся с явным purpose из закрытого набора; capabilities доступны только для разрешённого purpose.
3. Repository adapters получают transaction-bound context/connection из этого scope; им недоступны connect/commit/rollback.
4. Context-bound product/lifecycle операции принимают один неизменяемый `UserDataContext`, передаваемый без повторного захвата текущего поколения.
5. Payment остаётся отдельным lock domain и не получает generation capability автоматически.
6. Внешние вызовы Telegram/AI/provider выполняются только после выхода из локального UoW; неоднозначный результат фиксируется durable UNKNOWN/receipt workflow.
7. Nested UoW запрещён; одна операция не может незаметно открыть вторую connection.
8. Readiness остаётся read-only и не запускает DDL/migration.
9. SQLite и PostgreSQL должны обеспечивать одинаковые observable invariants, хотя физические механизмы блокировок различаются.
10. Внедрение выполняется по одному use case и сопровождается contract tests на один connection identity, один commit/rollback, exact CAS, lock order и crash/ambiguous commit recovery.

Этот раздел не является разрешением на реализацию и не выбирает конкретный API/имена классов.

## 8. Сопоставление с G91/G92: подтверждения и уточнения

- G91 правильно требует composed UoW как мост между независимыми domain repositories.
- G92 правильно назначает transaction manager владельцем connection и запрещает repository-owned connection.
- Проверенные текущие Protocols пока выражают transaction ownership внутри каждого repository, но не передают этот ownership между repositories.
- Наличие ExternalOperationCoordinator не закрывает композицию: он открывает UoW только своего repository.
- Reminder gateway boundary определена, но общий transaction scope для final authorization не представлен в интерфейсе ReminderQueue.
- Отсутствие `transaction_uow.py` подтверждено; однако само по себе создание файла не закроет проблему без изменения repository constructors/factories и adapters.

## 9. Последовательность следующих этапов

**G106 — Composed UoW API delta and capability ownership specification (static):**
- выбрать один из двух вариантов композиции: transaction manager с purpose-bound composed UoW либо единый application UoW factory;
- определить ownership и dependency direction без циклических импортов;
- описать адаптацию существующих repository Protocols без дублирования DTO и без nested UoW;
- связать каждый purpose с точным lock order и transaction participants;
- отделить read-only queries и external gateways от write UoW.

**G107 — Use-case migration order and adapter constructor delta (static):**
- разложить конкретные сценарии по безопасным вертикальным срезам;
- определить, какие Protocol signatures должны измениться и какие останутся совместимыми;
- составить parity/contract test matrix для SQLite и PostgreSQL.

Исходный код, адаптеры и тесты не менять до отдельного разрешения. Политические решения G34/D-01–D-10 не выводить из технической спецификации и не считать утверждёнными.

## 10. Ограничения и release status

G105 — статический анализ интерфейсов и документов. Он не подтверждает фактическую реализацию соединений, драйверов, commit/rollback, concurrency, migration readiness или runtime поведение.

**Static audit: COMPLETE.**  
**Source changes: NONE.**  
**Tests/compile/Actions: NOT RUN.**  
**Database/production: UNTOUCHED.**  
**Composed UoW implementation: NOT PROVEN.**  
**Release: NO-GO.**
