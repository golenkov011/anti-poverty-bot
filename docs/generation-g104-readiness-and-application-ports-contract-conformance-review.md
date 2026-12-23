# G104 — readiness and application ports contract conformance review

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC REVIEW / NO SOURCE PATCH  
**Проверенные исходники:** readiness_contracts.py, application_ports.py, generation_repository.py, external_operation_repository.py, external_operation_coordinator.py.  
**Сравниваемые спецификации:** G102, G103.

## 1. Цель и границы

G104 проверяет фактически созданные policy-neutral модули readiness_contracts.py и application_ports.py на соответствие G102/G103 и существующим контрактам репозитория.

Выполнено только чтение исходников и спецификаций через GitHub. Никакие модули не импортировались и не исполнялись. Не выполнялись тесты, compile, GitHub Actions, SQL, миграции, подключение к БД, сетевые/Telegram/provider операции, production или deployment действия.

## 2. Проверенная база исходников

| Файл | Blob SHA |
|---|---|
| readiness_contracts.py | bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d |
| application_ports.py | 71f7b9778026059951da403cd41958d29ade0150 |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc |
| external_operation_repository.py | 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0 |
| external_operation_coordinator.py | 6cfc0eb0027c28ee43996a2698cce61a9c0679f0 |

SHA — снимок на момент проверки. Перед любым последующим изменением файлы необходимо получить заново и сверить SHA.

## 3. Readiness contract — подтверждённые сильные стороны

- DTO неизменяемые: frozen dataclass и slots.
- Статусы представлены StrEnum.
- Временные отметки проверяются на timezone awareness.
- Списки миграций и receipts представлены tuple и ограничены 256 элементами.
- Дубликаты pending migration keys отклоняются.
- ReadinessRepository — read-only Protocol, не содержит метода миграции или изменения схемы.
- Контракт не принимает DSN, credentials, SQL-текст или endpoint в явном виде.
- Существующий GenerationRepository.schema_ready() -> bool не изменён, что сохраняет обратную совместимость.

## 4. Readiness contract — выявленные расхождения и пробелы

### R-01. Несовпадение словаря статусов с G102

G102 перечисляет candidate-статусы READY, MIGRATIONS_PENDING, INCOMPATIBLE, RESTORE_REPLAY_PENDING, UNKNOWN.

В readiness_contracts.py сейчас определены READY, NOT_READY, MIGRATION_REQUIRED, MIGRATION_IN_PROGRESS, UNKNOWN.

Это не эквивалентные машинные коды. В частности, текущий enum не позволяет однозначно отличить несовместимую схему от незавершённого replay после восстановления. До появления адаптеров и callers необходимо выбрать единый словарь и правила отображения. G102 был design candidate, поэтому это не автоматическое основание переписать enum; требуется согласовать каноническую модель.

### R-02. Report покрывает один context, а не полный readiness snapshot

Текущий SchemaReadinessReport описывает ровно один MigrationContextRef. G102 предусматривает per_context_status и дополнительные сведения о совместимости, ownership manifest, restore epoch и deletion replay.

Текущая форма подходит как атомарный отчёт одного контекста, но не закрывает полный агрегированный readiness report. Следует сохранить distinction между:
- per-context report;
- aggregate application readiness report.

Не следует помещать неограниченный словарь контекстов внутрь frozen DTO. Подходящий агрегат должен быть bounded immutable tuple.

### R-03. MigrationContextRef недостаточно ограничен

context_key и schema_version проверяются на непустоту, но длина не ограничена. Нужен согласованный предел и whitelist/формат ключей на уровне application policy. Сам DTO не должен принимать произвольные endpoint/connection strings как context_key.

### R-04. UTC не обеспечен

Текущий _require_aware проверяет только наличие timezone offset. Это гарантирует aware datetime, но не UTC. G102 для Clock прямо задаёт timezone-aware UTC datetime. Следует определить единый внутренний стандарт: нормализованный UTC либо строгий UTC offset, а не только awareness.

### R-05. Состояние receipt не выражено

MigrationReceiptRef содержит receipt_id, migration_key и optional applied_at. По нему нельзя однозначно различить pending, running, succeeded, failed или replay-required receipt. Если полный lifecycle receipt остаётся в G93, этот тип должен оставаться только opaque reference, а не использоваться как самостоятельное доказательство завершённой миграции.

### R-06. Не заданы межполевая семантика статуса и полей

Сейчас не проверяется, например:
- READY при непустом pending_migration_keys;
- MIGRATION_REQUIRED при пустом списке pending migrations;
- observed_schema_version относительно expected_schema_version;
- reason_code при NOT_READY/UNKNOWN.

Эти инварианты могут быть частью adapter/application policy, но должны быть документированы, чтобы разные backend adapters не возвращали противоречивые отчёты.

## 5. Application ports — подтверждённые сильные стороны

- Clock отделён от реализации времени и пригоден для dependency injection.
- OperationalQueueSummary неизменяемый и содержит только агрегированные счётчики.
- Счётчики проверяются как неотрицательные int, bool не принимается вместо int.
- OperationalReadModel имеет только read method.
- В DTO нет user IDs, prompts, answers, financial payloads, secrets или provider raw payloads.
- Модуль не импортирует БД/Telegram/provider implementation.

## 6. Application ports — выявленные расхождения и пробелы

### A-01. Clock не гарантирует UTC

Clock.now() описан как timezone-aware instant. Реализация DTO helper проверяет awareness, но не UTC. Это слабее G102, где требование UTC указано явно.

### A-02. OperationalReadModel уже, чем G102 capability intent

Текущий метод читает один queue_key и возвращает один OperationalQueueSummary. G102 дополнительно требует явные allowed contexts, bounded limits и freshness/source-context indicators.

Текущий контракт может остаться узким per-queue портом, но нельзя объявлять его полным operational read model G102. Для агрегированных/контекстных запросов нужен отдельный согласованный read contract, не unrestricted cross-context query.

### A-03. Не полностью ограничен queue_key

queue_key проверяется на непустоту, но не ограничен длиной и форматом. Требуется bounded key vocabulary или нормализованный формат, определённый вызывающим приложением.

### A-04. Не проверяется временная согласованность summary

oldest_pending_at проверяется на awareness и требует pending_count > 0, но может быть позже sampled_at. Следует запретить будущее oldest_pending_at относительно sampled_at либо явно документировать допустимую семантику clock skew.

### A-05. Не задано UTC/clock skew правило

Для lease expiry, queue age и recovery решения должны использовать единый временной стандарт. Контракт пока не задаёт точность, допустимый skew или монотонный источник для измерения длительности. Wall-clock UTC следует использовать для persisted timestamps; интервалы в процессе исполнения не должны полагаться на изменение системных часов.

## 7. Взаимодействие с существующими контрактами

- GenerationRepository.schema_ready() -> bool остаётся неизменённым. Новая readiness модель должна внедряться добавочно, затем callers/adapters переводятся по отдельной доказуемой матрице.
- ExternalOperationRepository также имеет собственную readiness границу. Один report не должен автоматически считаться доказательством готовности всех доменов.
- ExternalOperationCoordinator принимает Callable[[], datetime] и сам проверяет timezone awareness. Новый Clock Protocol пока не подключён и не является drop-in заменой без адаптера.
- Никакой caller closure этими двумя файлами не доказан.
- Никакая DB readiness или migration state фактически не проверялась.

## 8. Рекомендуемая последовательность исправления

1. Согласовать канонические readiness status codes и соответствие G102/G93.
2. Зафиксировать отдельные модели per-context readiness и aggregate readiness.
3. Установить единый UTC contract для Clock и persisted timestamps.
4. Ограничить context_key и queue_key по длине/формату.
5. Зафиксировать receipt semantics и запрет противоречивых status/field combinations.
6. Добавить operational query boundary с explicit allowed contexts и bounded result size, не расширяя доступ без контроля.
7. Только после этого подготовить source diff; перед изменением повторно сверить все SHA.
8. После отдельного разрешения на тестирование — проверить DTO validation, Protocol conformance и parity с существующими callers/adapters.

## 9. Permission and execution boundary

Текущее разрешение владельца покрывает создание readiness_contracts.py и application_ports.py. Оно не является разрешением на дальнейшее изменение этих исходников, существующих модулей, адаптеров, миграций, тестов, Actions, БД или production.

G104 поэтому является только документированным статическим аудитом. Исправления исходников не применялись.

## 10. Итог

- Два новых модуля существуют и читаются из GitHub.
- Их структура безопасно отделена от persistence и внешних эффектов.
- Они ещё не полностью соответствуют более широким G102 требованиям.
- Главные открытые темы: единый словарь readiness статусов, aggregate readiness, UTC, bounded context/key identifiers, receipt semantics и bounded operational context reads.
- Runtime correctness, backend parity и caller integration не подтверждены.

**Static conformance review: COMPLETE.**  
**Source changes in G104: NONE.**  
**Tests/compile/Actions: NOT RUN.**  
**Database/production: UNTOUCHED.**  
**Readiness/runtime integration: NOT PROVEN.**  
**Release: NO-GO.**
