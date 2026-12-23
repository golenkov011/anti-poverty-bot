# G82 — static indirect storage callgraph audit

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: статический аудит исходников ветки; runtime, DB и тесты не запускались.

## 1. Объём и воспроизводимость

Сверен recursive Git tree ветки на commit `919e51b09b66938275f4a0c4baaaae9c20758430`. Tree содержит 59 Python-файлов: 27 файлов приложения/инструментов и 32 файла тестов. Для G82 проверены все 27 нетестовых Python-файлов; тестовые файлы не считаются production callsites.

Production-файлы:
`_main__.py`, `ai_assistant.py`, `app/polling.py`, `app/safe_logging.py`, `bot.py`, `commercial.py`, `commercial_storage.py`, `diagnostic.py`, `external_operation.py`, `external_operation_contract_fakes.py`, `external_operation_coordinator.py`, `external_operation_repository.py`, `financial_tools.py`, `generation_models.py`, `generation_repository.py`, `legacy_generation_migration.py`, `legacy_migration_batch_planner.py`, `main.py`, `models.py`, `product_repository.py`, `product_repository_contract_fakes.py`, `reminder_repository.py`, `storage.py`, `tools/generation_callsite_manifest.py`, `tools/generation_manifest.py`, `tools/generation_migration_scope_validator.py`, `tools/generation_profiler.py`, `tools/generation_table_ownership_validator.py`.

Проверены импорты storage modules, qualified references, динамические import/eval/exec patterns, DB connection factories, SQL execute patterns, а также прямые связи storage modules между собой. Это статический pattern-based review, не полноценный AST/dataflow proof.

## 2. Найденная цепочка доступа к данным

| Уровень | Файл | Наблюдение | Значение для миграции |
|---|---|---|---|
| Telegram handlers | `bot.py` | Импортирует функции из `storage` и `commercial_storage` напрямую | G54 покрывает эти прямые API callsites |
| Commercial handlers/workers | `commercial.py` | Импортирует коммерческие API и отдельно `get_user` из `storage` | G54 покрывает прямые импортированные вызовы; worker callers остаются PRODUCT |
| Commercial storage | `commercial_storage.py` | Импортирует из `storage`: `get_db`, `_execute`, `_backend`, `_save_user_record`, `_validate_progress_payload`, `StorageError` | Это существенная транзитивная связь; коммерческий слой использует общую DB connection/SQL backend абстракцию |
| Core storage | `storage.py` | Владеет `get_db()`, `_execute()`, backend selection и connection factories | Физический DB access layer сейчас централизован здесь |
| Startup | `main.py` | Импортирует и вызывает `init_db()` и `init_commercial_db()` | Startup выполняет два schema-changing initializer до запуска приложения; соответствует G75–G78 |
| New foundation | `generation_repository.py`, `external_operation_repository.py`, `product_repository.py`, `reminder_repository.py` | В проверенных файлах только Protocol/DTO contracts, без импорта старых storage modules и без DB connection | Конкретного adapter cutover пока нет |

## 3. Alias, dynamic dispatch и скрытые пути

- В проверенных production-файлах не найдено дополнительных импортов `storage`/`commercial_storage` через `__import__` или `importlib.import_module`.
- Не найдено использования `eval()`/`exec()` как пути динамического вызова storage API.
- Не обнаружены дополнительные qualified calls вида `storage.some_api` или `commercial_storage.some_api` вне импортных границ, которые добавляли бы отдельные app caller rows.
- `getattr()` встречается в Telegram object compatibility/field access и в вспомогательных структурах; найденные использования не образуют динамический dispatch к storage API.
- Условный импорт `psycopg` находится внутри `storage.get_db()` и выбирает backend driver, а не произвольный модуль/репозиторий.
- `commercial_storage.py` напрямую использует `conn.execute` для локальных schema checks/transaction boundaries и делегирует connection и placeholder adaptation в `storage.py`. Это внутренние SQL callsites, а не новые импортированные API из G54. Они должны быть учтены в adapter extraction и SQL inventory.
- `storage.py` содержит SQLite/PostgreSQL connection factory и legacy schema migration path. Это не внешний caller, но обязательная точка разреза S0/C1/P1/PAY1/AI1 и read-only readiness.

## 4. Dynamic SQL / direct connection audit

### `storage.py`
- `get_db()` выбирает PostgreSQL или SQLite через `STORAGE_BACKEND`; `DATABASE_URL` само по себе не переключает backend.
- `_execute()` нормализует placeholder style.
- Есть legacy SQLite schema migration/rebuild logic, включая `DROP TABLE` и `ALTER TABLE`; она должна оставаться отдельным явно разрешённым migration path, не частью runtime readiness.
- Connection factory не является generation-aware: новый immutable context не передаётся в `get_db()` как owner scope. Фильтры и ownership должны быть обеспечены repository/UoW слоем.

### `commercial_storage.py`
- Прямые `conn.execute` в начале файла используются для introspection таблиц/колонок/индексов.
- Несколько транзакционных участков используют `BEGIN IMMEDIATE`; при адаптации требуется сохранить согласованный lock order и доказать SQLite/PostgreSQL parity.
- Коммерческий слой разделяет домены логически в функциях, но физически использует тот же connection factory из `storage.py`. Это не означает, что все домены можно объединить в одну транзакцию/ownership boundary.

### `tools/generation_profiler.py`
- Отдельный инструмент schema/data profiler, не импортируемый application modules.
- SQLite open path ограничивается разрешённым root и `mode=ro`, затем устанавливается и проверяется `PRAGMA query_only=ON`.
- PostgreSQL profiler проверяет `SHOW transaction_read_only`.
- Динамически формируемые SQL identifiers берутся из introspected catalog names и проходят quoting; row profiling ограничен агрегатами/метриками, без извлечения user payloads согласно module contract.
- Инструмент всё равно требует явного запуска на отдельно разрешённой тестовой БД; в G82 он не запускался и никакого DB подключения не было.

## 5. Сверка с G54/G81

G54 остаётся точным инвентарём прямых imported storage API callsites:
- 140 row IDs;
- 156 прямых вызовов;
- 97 сгруппированных API/source/classification групп в G81;
- все 140 ID сохранены в G81.

G82 не обнаружил нового app-level прямого storage caller файла вне `bot.py`, `commercial.py` и `main.py` в проверенном production Python tree. Однако G54 не является полным SQL callsite inventory: внутренние SQL операции `storage.py`/`commercial_storage.py`, connection factory и schema initializer должны отслеживаться отдельными migration inventories G48/G53/G75/G77/G78.

**Важная оговорка:** отсутствие regex-совпадений не доказывает отсутствие всех косвенных вызовов. Не проверены runtime monkey-patching, сторонние библиотеки, import hooks, динамические плагины, внешние deployment entrypoints и не-Python скрипты. До AST-based validation и runtime tests нельзя заявлять абсолютное отсутствие обходных путей.

## 6. Обязательные архитектурные выводы

1. Один общий connection factory может остаться инфраструктурной деталью, но не должен подменять доменные repository boundaries.
2. `commercial_storage.py` нельзя мигрировать как единый монолит: PRODUCT, PAYMENT, CONSENT_EVIDENCE, AI/MIXED и OPERATIONAL должны быть разнесены по своим bounded contexts.
3. `storage.get_db()` и `storage._execute()` требуют явного adapter/connection port; application handlers не должны обращаться к ним напрямую.
4. Startup schema changes должны быть вынесены из `main()` в versioned migration commands; runtime startup только проверяет readiness.
5. Legacy money migration и другие data-changing rebuilds не должны запускаться неявно при старте.
6. G54 row closure и внутренний SQL migration closure — два разных набора доказательств; закрытие одного не закрывает другой.

## 7. Статус и запреты

- Это статический source review; код приложения не изменён.
- Не запускались тесты, Python compile, GitHub Actions или runtime.
- Не открывались DB connections; не выполнялись schema/data reads, DDL, DML или migrations.
- Не затрагивались Neon, Infrlo, Telegram, AI/payment providers, production, deploy, secrets и PR workflow.
- Старые Infrlo SQLite данные не входят в область миграции.
- G34 и D-01–D-10 остаются OPEN; одобрение владельца не предполагается.
- Release remains NO-GO.

## 8. Следующий безопасный пакет

G83: построить точную функцию-табличную карту внутренних SQL entrypoints в `storage.py` и `commercial_storage.py`, сопоставить каждую функцию с G48/G53/G75 и доменными миграциями S0/C1/P1/P2/PAY1/AI1/OPS1. Отдельно обозначить DDL, DML, read paths, schema introspection и shared transaction helpers. Только статический анализ, без исполнения SQL.
