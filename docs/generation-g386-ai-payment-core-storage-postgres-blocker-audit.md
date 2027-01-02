# G386 — аудит конечных SQL-путей AI, payment services и core storage

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `fa8864deb90f78455f81a72cfccca5ea0c69d7e4` (G385)  
Тип работы: read-only source audit; без изменения runtime-кода, SQL, схемы и БД.

## 1. Итог

G386 подтвердил два самостоятельных PostgreSQL blocker:

1. **AI reservation finalization остаётся прямым SQL путём.** Вызовы `settle_ai_request_by_id` / `fail_ai_request_by_id` делегируют в `_finish_ai_request`, который напрямую открывает `get_db()`, блокирует строку `ai_requests` через `FOR UPDATE` на PostgreSQL, обновляет `ai_usage` и затем `ai_requests` в одной транзакции.
2. **Пять критичных payment/subscription services явно SQLite-only.** Их `_connection_factory()` отвергает любой backend кроме SQLite, а `_manager()` создаёт только `create_sqlite_transaction_manager`. Переключение `STORAGE_BACKEND=postgres` не переводит эти сервисы на PostgreSQL; они завершаются ошибкой до выполнения UoW.

Также `storage.init_db()` при старте приложения создаёт таблицы и запускает legacy money migration, а текущие core storage wrappers содержат старый прямой SQL слой. Это подтверждает G382 и дополняет G385.

## 2. AI request terminal path

### 2.1. Caller chain

`commercial.py`:
- `settle_ai_request_by_id(request_id, input_tokens, output_tokens, actual_cost_kopecks)`;
- `fail_ai_request_by_id(request_id)`.

Обе функции делегируют в `commercial_storage._finish_ai_request()`:
- settled → `_finish_ai_request(status="settled", ...)`;
- failed → `_finish_ai_request(status="failed")`.

Это реальный runtime path, не только helper/test code.

### 2.2. Точные SQL операции

`_finish_ai_request()`:
1. открывает `get_db()`;
2. PostgreSQL ветка: `SELECT user_id,period,reserve_kopecks,status FROM ai_requests WHERE request_id=? FOR UPDATE`;
3. проверяет, что запись существует и имеет статус `reserved`;
4. выполняет UPDATE `ai_usage`: снимает точную резервную сумму, добавляет фактические input/output tokens и actual cost только для settled;
5. выполняет UPDATE `ai_requests`: фиксирует terminal status, settled_at, token counts и actual cost;
6. требует affected-row count = 1 для обоих UPDATE; при несоответствии возвращает False до commit, чтобы откатить транзакцию;
7. commit выполняется один раз.

**Требуемые операции по таблицам:**
- `ai_requests`: SELECT с row lock и UPDATE;
- `ai_usage`: UPDATE.

Это не USER_DATA UOW capability. До включения PostgreSQL нужно либо перевести данный path на отдельную AI usage capability/UoW с теми же атомарными инвариантами, либо изолировать его как самостоятельный ограниченный service boundary. Просто добавить таблицы в общий runtime GRANT manifest недостаточно.

## 3. Payment и subscription services: подтверждённая SQLite-only граница

В каждом из пяти модулей проверены `_connection_factory()` и `_manager()`:

| Модуль | Guard в `_connection_factory()` | Manager |
|---|---|---|
| `payment_confirmation_service.py` | требует `_backend() == "sqlite"`, иначе RuntimeError: WP-B3 requires SQLite adapter | `create_sqlite_transaction_manager` |
| `payment_intent_service.py` | требует SQLite, иначе RuntimeError: WP-B2 requires SQLite adapter | `create_sqlite_transaction_manager` |
| `payment_refund_service.py` | требует SQLite, иначе RuntimeError: payment refund requires SQLite adapter | `create_sqlite_transaction_manager` |
| `subscription_update_service.py` | требует SQLite, иначе RuntimeError: WP-B4.2 requires SQLite adapter | `create_sqlite_transaction_manager` |
| `subscription_cancellation_service.py` | требует SQLite, иначе RuntimeError: subscription cancellation requires SQLite adapter | `create_sqlite_transaction_manager` |

### 3.1. Какие сценарии этим блокируются

- Payment inbox: запись Telegram payment event, review и settlement.
- Payment intent: reserve, start, finish и pre-checkout claim.
- Refund: reserve/claim/RUNNING, finalize, UNKNOWN/NEEDS_REVIEW и evidence-based reconciliation.
- Subscription update: inbox receipt, применение update и reconciliation отмены.
- Subscription cancellation: reserve, claim, provider call lifecycle, finalize и review.

Модули используют соответствующие purpose-bound UoW capabilities и это правильная архитектурная граница. Но на текущем HEAD backend реализации для этих сервисов подключены только к SQLite. Поэтому нельзя считать PostgreSQL payment flow готовым на основании наличия backend-neutral протоколов или PostgreSQL session/factory из G373.

**Вывод:** до отдельной реализации PostgreSQL transaction manager + всех требуемых capability adapters production switch на PostgreSQL запрещён. Отсутствие adapter нельзя обходить прямыми SQL функциями из `commercial_storage.py`.

## 4. Core storage: активные и legacy пути

### 4.1. Startup path

`main.main()` перед созданием Telegram Bot выполняет:
- `storage.init_db()`;
- `commercial_storage.init_commercial_db()`.

В `storage.init_db()`:
- PostgreSQL ветка выполняет CREATE TABLE IF NOT EXISTS для `user_answers`;
- вызывает `_migrate_postgres_money_schema()`;
- затем выполняет CREATE TABLE IF NOT EXISTS для `diagnostic_progress`;
- commit.

`_migrate_postgres_money_schema()` читает `information_schema.columns` с жёстким `table_schema='public'`, затем в зависимости от обнаруженной схемы может:
- проверять некорректные значения;
- ALTER TABLE / RENAME COLUMN;
- DROP DEFAULT;
- UPDATE NULL → 0;
- ALTER COLUMN TYPE BIGINT;
- SET NOT NULL;
- SET DEFAULT.

Это DDL и data migration, не read-only readiness. Оно должно быть исключено из обычного runtime startup и выполняться только отдельным утверждённым migration/bootstrap процессом. Отдельно нужно решить namespace: G378/G382 уже зафиксировали, что целевой schema не выбран, а legacy code предполагает `public`.

### 4.2. Core storage helpers

`storage.py` содержит прямые SQL helpers:
- `get_user`: SELECT `user_answers`;
- `save_user`: INSERT/ON CONFLICT UPDATE `user_answers`;
- `complete_diagnostic`: запись `user_answers` + DELETE `diagnostic_progress`;
- `save_progress`: INSERT/ON CONFLICT UPDATE `diagnostic_progress`;
- `get_progress`: SELECT `diagnostic_progress`;
- `delete_progress`: DELETE `diagnostic_progress`;
- `delete_user`: DELETE `diagnostic_progress` и `user_answers`.

В текущем `bot.py`:
- импортируется `save_user`, но фактических вызовов `save_user()` в модуле нет;
- нет вызовов legacy `get_user()`, `complete_diagnostic()`, `save_progress()`, `get_progress()`, `delete_progress()`, `delete_user()`;
- диагностические progress/finalization пути используют USER_DATA UOW wrappers/capabilities.

Поэтому эти helpers нельзя автоматически включать в active runtime grants только из-за существования или импорта. Их нужно считать legacy/compatibility surface до полного repository-wide caller proof; не удалять в рамках аудита.

### 4.3. Backend connection path

`storage.get_db()` для PostgreSQL открывает psycopg connection напрямую из `DATABASE_URL`, а `_execute()` заменяет placeholder `?` на `%s`. Этот общий connector сам по себе не предоставляет purpose-bound capability или authorization fence. Прямые SQL функции, использующие его, обходят архитектурный контракт UoW.

Это особенно важно для `commercial_storage._user_data_transaction_manager()`: он остаётся SQLite-only, несмотря на то что некоторые соседние direct SQL functions могут использовать общий `get_db()`. Нельзя делать вывод, что весь модуль поддерживает PostgreSQL, только потому что его connection helper знает PostgreSQL backend.

## 5. Сводка прав и архитектурных границ

| Контур | Текущая реализация | PostgreSQL verdict |
|---|---|---|
| USER_DATA capabilities | SQLite adapters; PostgreSQL adapters отсутствуют по G371 | BLOCKED |
| Payment confirmation | SQLite-only service manager | BLOCKED |
| Payment intent | SQLite-only service manager | BLOCKED |
| Payment refund | SQLite-only service manager | BLOCKED |
| Subscription update | SQLite-only service manager | BLOCKED |
| Subscription cancellation | SQLite-only service manager | BLOCKED |
| AI request settle/fail | direct SQL в `commercial_storage` | требуется отдельный capability/adapter contract |
| Core storage startup | DDL + data migration при старте | BLOCKED до отделения миграций |
| Legacy core storage helpers | прямой SQL; активный caller в bot не подтверждён | не включать в grants без caller proof |
| Reminder worker | прямые SQL операции + UOW смеси | требуется отдельный worker/capability boundary |

## 6. Рекомендуемый порядок работ

1. **Не включать PostgreSQL runtime и не менять `STORAGE_BACKEND`.** Текущие payment/subscription services явно fail closed на PostgreSQL.
2. Спроектировать единый PostgreSQL transaction manager/session integration для пяти payment/subscription services и USER_DATA capabilities; не создавать отдельные конкурирующие connection/session lifecycles.
3. Реализовать capability adapters последовательно по утверждённым границам: transaction/session → fence → USER_DATA → payment inbox/intent/settlement/refund → subscription update/cancellation → tests.
4. Перевести `_finish_ai_request` на purpose-bound AI capability с атомарным обновлением `ai_requests` и `ai_usage`.
5. Вывести `init_db()` / `init_commercial_db()` из обычного runtime startup; создать отдельный migration/bootstrap runner только после отдельного owner approval и выбора точного disposable target.
6. Подтвердить legacy storage caller graph и только затем решать, удалять ли совместимые helpers или оставлять отдельный доступ.
7. После реализации — PostgreSQL 17 integration tests на точной одобренной disposable базе, затем отдельный security/grants readiness review. Никаких production grants до этого.

## 7. Verification и ограничения

- Прочитаны исходники `commercial_storage.py`, `storage.py`, `main.py`, `bot.py` и пяти service modules: payment confirmation, payment intent, payment refund, subscription update, subscription cancellation.
- Проверены реальные wrappers и их конечные SQL/UoW пути на уровне исходного кода.
- Тесты не запускались.
- Neon/PostgreSQL не подключались; каталоги, grants, ownership и schema не инспектировались.
- Не изменялись code, tests, SQL, DDL, DB, Neon, role grants, runtime config, deployment, merge или PR.
- GitHub Actions не запускались.

## 8. Результат

G386 закрывает важный пробел G385: наличие PostgreSQL session/factory не означает, что payment stack может работать на PostgreSQL. Пять ключевых сервисов сами запрещают PostgreSQL backend и используют SQLite manager. До появления согласованного PostgreSQL manager/adapters и отделения startup DDL безопасный PostgreSQL runtime невозможен.

Следующий этап G387: собрать единый dependency-ordered implementation packet для PostgreSQL session → capabilities → adapters → integration tests, сопоставив его с уже одобренными G372–G374 и G371. Документ должен чётко разделить уже одобренные source-only slices и то, что всё ещё требует отдельного owner approval.
