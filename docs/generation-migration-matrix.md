# Generation ID — матрица миграции SQLite/PostgreSQL

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: статический проектный документ; SQL и runtime-код не применялись.

## 1. Цель

Документ переводит Generation Foundation из общей архитектуры в конкретный порядок миграции существующих таблиц. Главный инвариант: ни одна продуктовая операция не должна читать или изменять данные закрытого/чужого поколения, а повторное согласие создаёт новый изолированный набор данных.

Таблицы и имена сверены со статически прочитанными `storage.py` и `commercial_storage.py` текущей ветки. Перед реализацией требуется повторно сверить актуальные DDL и все SQL call sites, поскольку этот документ не является миграционным скриптом.

## 2. Правила совместимости SQLite и PostgreSQL

### 2.1. Типы и идентификаторы

| Назначение | SQLite | PostgreSQL |
|---|---|---|
| generation_id | TEXT с каноническим UUID | UUID предпочтительно; TEXT допустим только при едином контракте |
| user_id | INTEGER | BIGINT |
| generation_no | INTEGER | BIGINT |
| timestamps | TEXT UTC ISO-8601 | TEXT UTC ISO-8601 на первом этапе; переход на TIMESTAMPTZ — отдельное изменение |
| boolean flags | INTEGER 0/1 | BOOLEAN либо INTEGER, но единообразно в адаптере |
| counters / kopecks | INTEGER | BIGINT |

Не смешивать UUID-строки с разным регистром/форматом. Генератор ID должен создавать UUID v4/рандомный UUID; значение из callback или пользовательского ввода не принимается.

### 2.2. DDL и миграционный стиль

- Все DDL выполняются через отдельные migration-функции, а не неявно в каждом старте бота.
- Миграция имеет идентификатор и запись в `schema_migrations` с checksum/временем; повторный запуск проверяет фактическую схему, а не только наличие номера.
- SQLite миграции, требующие изменения PRIMARY KEY, выполняются через create-copy-validate-swap в транзакции с резервной копией и проверкой индексов/триггеров. Не полагаться на `ALTER COLUMN` или одинаковую поддержку partial indexes.
- PostgreSQL изменения сначала expand-only; тяжёлый backfill отдельными ограниченными batch-транзакциями; NOT NULL/unique constraints — отдельная contract-фаза.
- Не использовать общий `CREATE TABLE IF NOT EXISTS` как доказательство корректной версии существующей таблицы.
- SQL placeholders остаются через существующий `_execute`; динамические имена таблиц/столбцов только из фиксированного allowlist.
- Не держать транзакцию открытой во время внешних HTTP запросов.
- Любая ошибка схемы/неизвестная версия — startup fail closed.

## 3. Целевая матрица таблиц

Обозначения:
- **G** — добавить generation_id, сделать обязательным после backfill.
- **G+PK** — generation_id включается в натуральный PK/unique constraint.
- **G+FK** — связь на родительскую сущность должна включать generation_id (или составной FK).
- **P** — отдельный payment/operational bounded context; не переносить в product generation автоматически.
- **R** — retention/legal review; решение о сроках и полях отдельно.

| Таблица | Текущий ключ/связь (по текущему DDL) | План | Критичная проверка |
|---|---|---|---|
| `user_answers` | PK `user_id` | G+PK: PK (`user_id`, `generation_id`) либо generation_id PK + user_id index | `_save_user_record`, get/save/complete diagnostic должны принимать context |
| `diagnostic_progress` | PK `user_id` | G+PK | Сохранение/восстановление шага и last_message_id только внутри generation |
| `financial_snapshots` | PK `snapshot_id`, user_id | G | Все выборки/trim/snapshot insert фильтруют generation |
| `plan_diagnostic_links` | PK `plan_id`, user_id, snapshot_id | G+FK | Plan и snapshot принадлежат одному generation |
| `action_plan_revisions` | PK `plan_id`, unique previous_plan_id partial | G+FK | Unique previous_plan_id становится generation-scoped; план не ссылается на старое поколение |
| `action_tasks` | PK `task_id`, user_id, plan_id | G+FK | task_id lookup, list/update/done/reschedule/archive фильтруют generation |
| `task_schedule_events` | PK `event_id`, task_id, user_id | G+FK | Event generation совпадает с задачей |
| `user_reminders` | PK `user_id` | G+PK | Настройки нового поколения не наследуют старые |
| `task_reminders` | PK `task_id`, user_id | G+FK | Worker join на active generation перед отправкой |
| `ai_consents` | PK `user_id` | G+PK | AI consent отдельный и не наследуется |
| `privacy_acceptances` | PK `user_id` | G+PK + R | Текущая версия согласия относится к конкретному generation |
| `terms_acceptances` | PK `user_id` | G+PK + R | Отдельная цель и срок хранения; не удалять автоматически по аналогии с privacy |
| `ai_usage` | PK (`user_id`, `period`) | G+PK: (`generation_id`, `period`) + user index | Бюджет не переносится между поколениями |
| `ai_requests` | PK `request_id`, user_id | G | Pending request старого поколения не settlement в новом |
| `ai_request_reconciliation_confirmations` | PK `request_id`, admin_id | G+FK через request | Старое подтверждение не может закрыть новый request |
| `expense_breakdowns` | PK `user_id` | G+PK | TTL cleanup и /expenses_view/delete scoped |
| `payment_intents` | PK `payload`, user_id | P + R | Незавершённый checkout должен быть отнесён к исходному поколению или закрыт по политике; payload не переиспользовать |
| `payment_recovery_confirmations` | PK `charge_id`, user/admin | P + R | Восстановление первого платежа — точная payment chain, не открытие product generation |
| `payments` | PK `charge_id` | P + R | Сохранить платёжный аудит; минимизация и срок отдельно |
| `telegram_payment_events` | PK `charge_id` | P + R | Inbox идемпотентен, но не даёт доступ в новое поколение |
| `confirmed_payment_reviews` | PK `charge_id` | P + R | Review не может восстановить product data |
| `subscriptions` | PK `user_id` | P + R | Entitlement не равно согласию; новая generation не наследует данные |
| `telegram_subscription_chains` | PK `initial_charge_id` | P + R | Точная chain/charge; не удалять при обычном privacy revoke |
| `subscription_cancel_confirmations` | PK `initial_charge_id` | P + R | Операционный след с ограниченным доступом |
| `payment_user_locks` | PK `user_id` | P + R | Оставить отдельным lock domain; не смешивать lock order без анализа |
| `generation_operation_intents` | новая таблица | generation_id + event_id unique | Идемпотентный close/replay |
| `user_data_generations` | новая таблица | PK generation_id; unique user/generation_no | Единственное active поколение; state transitions |

## 4. Особые связи и опасные места

### 4.1. Tasks и plans

Текущая схема использует task UUID и plan UUID, но generation fence должен проходить через всю цепочку:
- `action_tasks.generation_id`;
- `action_plan_revisions.generation_id`;
- `plan_diagnostic_links.generation_id`;
- `task_schedule_events.generation_id`;
- `task_reminders.generation_id`.

Все операции по task_id дополнительно проверяют user_id и generation_id. Нельзя считать UUID достаточной авторизацией. При reschedule/complete/archive обновление должно иметь optimistic concurrency и generation predicate.

### 4.2. AI

- Резерв бюджета и строка `ai_requests` создаются в рамках того же generation context.
- Settlement допускается только для того же request_id + generation_id.
- Ручная сверка администратора подтверждает конкретный запрос, но не меняет generation.
- Если ответ провайдера пришёл после закрытия generation, не доставлять его и не записывать usage в новое поколение.
- Не отправлять AI-запрос, если проверка поколения/согласия/подписки недоступна.

### 4.3. Reminders

- Worker выбирает due rows только вместе с активным generation.
- Проверка active state непосредственно перед Telegram send обязательна.
- Между выборкой и отправкой поколение может закрыться; поэтому нужна вторая проверка и понятная race policy. Для строгого fencing нельзя считать предварительный SELECT достаточным.
- После close старые reminder rows удаляются/отключаются в пределах generation; новый generation получает чистые настройки.

### 4.4. Payments

- Telegram charge history, payments и subscription chain — доказательства платёжного процесса, не продуктовые данные поколения.
- Старый payment event не должен воскрешать закрытое поколение.
- Оплата может оставаться юридически/операционно необходимой записью после удаления аккаунта; точный состав и retention требует решения владельца и юриста.
- Нельзя присоединять старые payment records к новой generation без явного policy и проверенного mapping.
- Закрытие generation не вызывает повторный Telegram cancel/refund API.

## 5. Миграционный порядок по фазам

### Фаза 0 — inventory (без DDL)

**Статус на 23.12.2026: source-level inventory выполнен частично и документирован.**

- Выполнено: статическая карта 25 явных CREATE TABLE, полей, PK, индексов и обнаруженных additive migrations в `docs/generation-ddl-source-map.md`.
- Выполнено: статический аудит CRUD entrypoints, worker/FSM/AI callsites и generation fence gaps в `docs/generation-callsite-fence-audit.md`.
- Не выполнено: read-only профилирование реальных SQLite/PostgreSQL каталогов. Источник DDL не доказывает live schema или то, что все legacy migrations уже применены.
- Не выполнено: runtime-сопоставление SQL callsites и тестов на обеих реальных БД.

Оставшиеся шаги:
1. Сверить live DDL SQLite и PostgreSQL read-only профилями после разрешённого окна и только на разрешённых тестовых контурах.
2. Довести статический список SQL callsites до полного function-to-table coverage, включая динамически собранные запросы и все JOIN/subquery paths.
3. Утвердить по каждой таблице `UserDataContext` contract, key/index transition, retention class и delete semantics.
4. Зафиксировать row counts, distinct user counts, индексы, constraints и orphan checks в тестовой копии.
5. Никаких изменений production и никаких предположений о пустой БД.

### Фаза 1 — expand schema
1. Создать `schema_migrations`, `user_data_generations`, `generation_operation_intents`.
2. Добавить nullable `generation_id` к product tables.
3. Создать временные индексы по (user_id, generation_id) и generation_id.
4. Не менять существующие PK/unique constraints.
5. Новая версия приложения пока продолжает прежний путь; Generation Foundation выключен.

### Фаза 2 — legacy mapping/backfill
1. Создать ровно одно legacy generation на каждого пользователя, у которого есть продуктовые данные.
2. Не активировать его автоматически, если актуальное privacy consent отсутствует или версия устарела.
3. Заполнить generation_id в родительских сущностях первыми: profiles/progress, snapshots, plans, tasks.
4. Затем заполнить зависимые таблицы: links, revisions, task events, task reminders, AI requests/confirmations.
5. Для таблиц с user_id PK (expenses/reminders/consents/AI usage) использовать однозначную связь пользователя с legacy generation.
6. Payment tables не backfill-ить автоматически.
7. Каждый batch фиксирует checkpoint; повторный запуск не дублирует строки и не меняет уже заполненные generation_id.
8. Неоднозначные orphan rows помещать в quarantine/review, не угадывать generation.

### Фаза 3 — validation
Для каждой таблицы:
- count before/after;
- NULL generation_id count = 0 для product rows;
- orphan generation count = 0;
- cross-user parent-child mismatch = 0;
- duplicate natural key within generation = 0;
- строки закрытых поколений не попадают в активные запросы;
- checksum/aggregate по критичным суммам/счётчикам не изменился.

### Фаза 4 — dual-read
- В тестовом контуре выполнять старый и новый read path и сравнивать результаты.
- Не выполнять двойные записи в две модели без отдельной идемпотентной стратегии.
- Любое расхождение блокирует включение fence.

### Фаза 5 — enforce fence
- Все product storage API получают UserDataContext.
- В каждой операции есть user_id + generation_id + active-state guard.
- Уникальные ограничения/UPSERT переводятся на generation scope.
- Старые API без контекста удаляются только после миграции всех handlers/workers.
- Startup fail closed при отсутствующей миграции или неизвестном состоянии.

### Фаза 6 — contract constraints
- Сделать generation_id NOT NULL.
- Создать новые PK/unique indexes после отдельной проверки дублей.
- Удалить старые ограничения только когда новый код больше не обращается к старой схеме.
- Для SQLite применить проверенный rebuild с сохранением всех индексов/триггеров; для PostgreSQL — отдельные DDL транзакции и проверка блокировок.

### Фаза 7 — external ledger and restore
- Внешний ledger и key management должны быть выбраны и проверены до включения destructive workflow.
- Restore replay до polling/workers.
- Неизвестный event/sequence/key version = no-go.

## 6. Требования к migration ledger

Рекомендуемая таблица:
- `migration_id` TEXT PRIMARY KEY;
- `checksum` TEXT NOT NULL;
- `started_at`, `completed_at`;
- `status` started/completed/needs_review;
- `backend_version`;
- `details_json` без персональных и финансовых значений.

Migration runner:
- получает advisory/SQLite write lock;
- проверяет checksum для уже применённого migration_id;
- если migration_id completed и checksum совпадает — no-op;
- если checksum отличается — hard fail;
- если status started/needs_review — запускает explicit recovery routine, не слепо повторяет DDL;
- не пишет секреты, URL подключения и строки пользовательских данных в details_json.

## 7. Минимальный набор fault-injection тестов

1. Crash после создания таблиц, до nullable columns.
2. Crash после добавления части nullable columns.
3. Crash в середине backfill batch.
4. Повторный запуск после commit batch, до checkpoint update.
5. Повторный запуск с тем же migration_id и другим checksum.
6. Два параллельных migration runner.
7. Два параллельных поколения одного user_id: UPSERT одного не меняет другое.
8. Close vs diagnostic save.
9. Close vs plan task complete/reschedule.
10. Close vs reminder selection/send.
11. Close vs AI provider response/settlement.
12. Старый payment event после создания нового generation.
13. Restore старого backup + replay deletion events.
14. Потеря HMAC key version / ledger unavailable.
15. SQLite DB с нестандартным индексом/trigger при rebuild — migration отказывается от потери объекта.
16. PostgreSQL lock timeout/deadlock — операция откатывается, generation не становится ложно active/closed.

Тесты должны быть параметризованы на SQLite и PostgreSQL, где это возможно. PostgreSQL integration tests должны работать только на отдельной тестовой ветке/БД и не использовать production DATABASE_URL.

## 8. Go/No-Go условия

**No-Go**, если:
- есть хотя бы одна продуктовая таблица с NULL/неоднозначным generation mapping;
- есть handler/worker без контекста;
- есть read/write query без generation predicate;
- old FSM/callback может писать в новое поколение;
- AI/reminder может доставить результат после close;
- restore replay не завершён;
- нет независимого ledger или доступной версии ключа;
- платежная обработка может открыть закрытые продуктовые данные;
- миграция не повторяема или не сохраняет custom indexes/triggers.

**Go** только после полного backfill, parity tests, fault-injection, restore replay и ручного утверждения.

## 9. Запреты на текущем этапе

- Этот документ не разрешает применять миграции к production.
- Не включать `STORAGE_BACKEND=postgres` в production.
- Не изменять Infrlo, Neon production, секреты, платные планы или внешние сервисы.
- Не переносить старую Infrlo SQLite базу.
- Не запускать GitHub Actions/runtime tests до разрешённого окна.
- Не объединять PR и не менять его базу/статус без отдельного согласования.

## 10. Связанные документы

- `docs/user-data-context-implementation-spec.md` — детальный контракт `UserDataContext`, его передача через handlers/FSM/storage/workers/AI, generation lifecycle, fencing и порядок PR-sized реализации.

- `docs/generation-ddl-source-map.md`
- `docs/generation-callsite-fence-audit.md`
- `docs/generation-foundation-spec.md`
- `docs/deletion-ledger-implementation-design.md`
- `docs/storage-parity-readiness.md`
- `docs/privacy-data-inventory.md`
- `docs/backup-restore-runbook.md`
- `docs/operations-recovery-runbook.md`

## Связанные документы по UserDataContext

- Реализационная спецификация: docs/user-data-context-implementation-spec.md.
- Статический CRUD/handler fence audit: docs/generation-callsite-fence-audit.md.
- Карта внедрения по конкретным функциям и обработчикам: docs/generation-callsite-implementation-map.md.

Карта callsites сверена по SHA исходников, указанным в самом документе. Это статическая подготовка; runtime-код и DDL не менялись, тесты не запускались.
- SQL/JOIN/bulk operations audit: docs/generation-sql-query-fence-audit.md.
- Transaction/locking/concurrency audit: docs/generation-transaction-concurrency-audit.md.


## Implementation blueprint

- `docs/generation-foundation-implementation-blueprint.md` — сводный пошаговый план реализации G0–G9: модули, типы и интерфейсы, state machine, концептуальная схема, SQLite/PostgreSQL transaction protocol, close saga, reminder/AI race handling, файловая карта, backfill, contract tests и блокирующие owner/legal/provider decisions.

Blueprint — документ подготовки. Он не меняет runtime-код/DDL и не разрешает destructive activation. Следующий безопасный пакет — G0 (чистые модели и проверки переходов); DB adapters, миграции и lifecycle activation остаются за отдельными gates.


## Generation Foundation — G0/G1 implementation status

- `generation_models.py`: чистые доменные типы, immutable `UserDataContext`, state machine validation, typed errors и deterministic operation fingerprint.
- `tests/test_generation_models.py`: unit contract cases добавлены, **не запускались**.
- `generation_repository.py`: backend-neutral `GenerationRepository` / `GenerationUnitOfWork` Protocols, immutable `GenerationRecord` и `GenerationOperationRecord`, exact-context validator, bounded unresolved-operation scan.
- `tests/test_generation_repository.py`: shape/validation contract cases добавлены, **не запускались**.
- Реальных SQLite/PostgreSQL adapters, DDL, миграций и подключений к БД пока нет.
- Fake/structural protocol checks не являются доказательством транзакционной атомарности или конкурентной безопасности реальных backend.
- Следующий пакет G2 — SQLite adapter; запуск runtime tests и подключение к реальной тестовой БД остаются в разрешённом окне и не затрагивают production.
- Подробный интерфейс и ограничения: `generation-foundation-implementation-blueprint.md`.


## G2 — SQLite adapter design

- Добавлен `docs/generation-sqlite-adapter-design.md`: explicit connection factory, изоляция от существующего `storage.get_db()`, read/write UoW, `BEGIN IMMEDIATE`, draft schema (не применялась), точные repository semantics, CAS/idempotency, безопасное отображение ошибок, 20 SQLite contract/concurrency tests и integration gates.
- Это design-only. `generation_sqlite.py` ещё не создан; DDL не применялся; SQLite-файл не открывался; runtime tests не запускались.
- Важное ограничение: G2 не может подменять текущий connection lifecycle и не должен автоматически брать `users_data.db`. Connection factory обязана передаваться явно.
- G2 implementation остаётся за отдельным gate до согласования retention/deletion-ledger/key custody и разрешённого окна backend tests.


### G2 static contract review update — 23.12.2026
- Уточнены три обязательных инварианта: SQLite connection factory без создания файла; insert generation → operation в одной транзакции из-за FK; CAS state transition проверяет точный operation intent.
- Проверено статически: текущие G0/G1 не импортируют DB-драйверы; `requirements.txt` и ранее установленный runtime Python 3.11 совместимы с использованием `StrEnum`.
- `get_active_generation` в read UoW не является блокировкой: все create/activate/close сценарии обязаны входить через write UoW и брать `BEGIN IMMEDIATE` до чтения состояния.
- Это уточнение контракта, не реализация. `generation_sqlite.py` отсутствует; DDL и миграции не применялись; тесты и Actions не запускались.

- Дополнительно закреплена DB-level ownership integrity: operation intent использует составной FK `(user_id, generation_id)` на generation, а parent содержит соответствующий UNIQUE key. Одной ссылки по UUID недостаточно для защиты от несоответствия владельца.


## G3 — PostgreSQL adapter design

- Создан `docs/generation-postgres-adapter-design.md`: explicit psycopg 3 connection factory, transaction lifecycle, persistent per-user mutex row, lock order user → generation → operation, row-level locks, CAS/idempotency, SQLSTATE mapping, draft PostgreSQL DDL и 24 contract/concurrency tests.
- PostgreSQL mutex row решает гонку создания первого поколения, когда generation row ещё отсутствует. Lock row сохраняется после закрытия поколения; его удаление запрещено.
- Существующая зависимость `psycopg[binary]>=3.2,<4` уже объявлена; новая зависимость не добавлялась.
- Это design-only. `generation_postgres.py` не создан; к Neon не подключались; DDL не применялся; тесты и Actions не запускались.
- Реальный row-lock/unique-index/isolation behavior должен быть подтверждён тестами на отдельной тестовой PostgreSQL базе, а не fake connection.


## G4 — Generation Coordinator design

- Создан `docs/generation-coordinator-design.md`: explicit-consent creation, immutable context capture, exact context fence, durable ACTIVE→CLOSING intent, external-step reconciliation, generation-scoped cleanup, final postconditions and controlled re-consent.
- Coordinator использует dependency injection для repository, consent evidence, deletion ledger, cleanup и exact subscription cancellation; не содержит SQL/HTTP/payment policy.
- Зафиксирован порядок блокировок: user mutex → generation → operation → product rows; payment lock не удерживается одновременно с generation locks.
- Важные fail-closed правила: ledger/Telegram unknown не приводит к слепому повтору; cleanup не выполняется до подтверждения обязательных шагов; success пользователю только после COMPLETED и postconditions.
- Это design-only. `generation_coordinator.py` не создан, runtime handlers/workers не изменялись, тесты и Actions не запускались.


## G5 — Durable operation journal and recovery

- Создан `docs/generation-operation-journal-recovery-design.md`: operation/step journal, immutable fingerprints, state transitions, lease/fencing, dependency graph, crash-window recovery, cleanup checkpoints, notification outbox, startup/replay gates, operator audit and aggregate metrics.
- Уточнено: истёкший lease не делает внешний non-idempotent шаг retryable; он переводится в unknown/reconciliation. Старый worker не может завершить локальный шаг с устаревшим fencing token.
- Cleanup batch и checkpoint должны фиксироваться атомарно; уведомление пользователю отделено от бизнес-завершения и не запускает повторно cleanup.
- Это design-only. Нет operation journal schema, recovery worker, outbox, DDL, runtime wiring; тесты и Actions не запускались.


## G6 status — product integration map

Создана статическая карта `docs/generation-g6-product-integration-map.md` (23.12.2026). Она связывает актуальные callsites и generation fence требования по пакетам G6A–G6G: диагностика/профиль; планы/задачи; reminders/workers; расходы/долги/накопления; AI; consent/revoke/delete и payment boundary; startup/recovery/backup.

Карта сверена с source SHA, перечисленными в документе. Это не live schema proof и не реализация. Runtime-код, DDL, миграции и БД не изменялись; тесты и Actions не запускались. Перед реализацией требуется повторно сверить все затронутые исходники и расширить function-to-table coverage при появлении новых callsites.


## G7 status — test coverage matrix

Создана `docs/generation-g7-test-coverage-matrix.md`. Статически сверены пять тестовых файлов: 184 объявленные test functions (8 generation models, 6 repository contracts, 21 profiler, 27 core storage, 122 commercial storage). Это число объявлений, не число успешно выполненных тестов.

Матрица фиксирует существующее покрытие и gaps: нет реальных generation adapters, product fence integration tests, полного race suite, live schema parity и restore/deletion-ledger replay proof. Ни один тест не запускался; runtime/Actions/DB остаются запрещены до отдельного разрешения.


## G8 — migration safety specification

Создана `docs/generation-g8-migration-safety-spec.md`: M0 source freeze/manifest; M1 read-only profile только разрешённой тестовой копии; M2 expand-only schema; M3 deterministic parent-first backfill с checkpoint и quarantine; M4 dual-read/shadow validation; M5 generation-aware key/constraint cutover; M6 rollback rehearsal и deletion-ledger replay до старта workers.

Документ описывает SQLite/PostgreSQL различия и gates, но не разрешает запускать их. На 23.12.2026 live profiles, DDL, backfill, contract tests и restore rehearsal не выполнялись. Legacy mapping, deletion ledger/key custody, consent/payment retention и target test DB остаются открытыми решениями.


## G9 — implementation readiness

Создан `docs/generation-g9-implementation-readiness.md`: сводный статус G0–G8; разделение независимых задач и owner-blocked decisions; tracks A–E; общие acceptance criteria; release NO-GO conditions; ограничения подготовительной работы до разрешённого runtime окна. G9 является статическим аудитом и не разрешает DB/DDL/migration/production actions.


## G10 — function-to-table/context-fence inventory

Создан `docs/generation-g10-function-table-fence-inventory.md` (blob SHA `ba76ff6bdbee1670054c6e04a3df2ffb24826d5d`). На source snapshot перечислены все 119 функций двух storage-модулей (17 `storage.py`, 102 `commercial_storage.py`), их прямые SQL references и context class. Дополнена карта handler/FSM/worker/startup.

G10 подтверждает, что generation fencing ещё не включён в действующие storage callsites. Особые gaps: user_id-only product ownership, generation-less reminder queue, FSM drafts без immutable context, AI quota/global spend boundary, mutable consent projection, отсутствие coordinator/deletion ledger/startup replay. Полный repo call graph и динамический SQL ещё не закрыты; G10 — статический inventory, не migration proof. Никаких DB/DDL/tests/Actions не выполнялось.


## G11 — machine-readable source coverage contract

Добавлены `docs/generation-function-table-manifest.json` (119 storage functions), `tools/generation_manifest.py` (pure AST source-coverage validator), `tests/test_generation_manifest.py` (6 synthetic contract tests) и `docs/generation-g11-source-coverage-contract.md`. Validator проверяет exact module-level function coverage и корректность classification/table-list metadata. Он не подтверждает полноту SQL table references или generation fencing; методы классов и весь repo call graph остаются за пределами manifest. Tests/Actions не запускались.


## G12 — full callsite/context propagation map

Создана `docs/generation-g12-full-callsite-context-propagation-map.md` (commit `6a8e8447f7d82156313ebdeffd781dfa6b9f44fe`). Сверены актуальные исходники и их blob SHAs; прямые storage imports/calls сопоставлены с handlers, FSM registrations, reminder worker и startup. Зафиксировано 156 прямых call expressions: 19 в `bot.py`, 135 в `commercial.py`, 2 в `main.py`.

Карта разделяет PRODUCT, CONSENT_EVIDENCE, PAYMENT и OPERATIONAL paths; задаёт immutable context capture для диагностики и каждого paid wizard, generation-bound task ownership, reminder envelopes/claims, AI request/provider/settlement/delivery fences, close saga и startup replay gate. Payment remains separate bounded context with unresolved cross-domain policy.

Ограничение: статический source audit; не доказывает полный transitive call graph, class methods или динамический SQL. Никакой generation fence ещё не внедрён. Tests/Actions/runtime/DB/DDL/migrations не запускались; production, Infrlo, Neon, secrets и PR workflow не изменялись.


## G13 — machine-readable caller coverage

Добавлены `docs/generation-callsite-manifest.json` (140 caller/API rows, 156 direct function calls), `tools/generation_callsite_manifest.py` (AST-based pure validator) и `tests/test_generation_callsite_manifest.py` (6 synthetic tests). Manifest фиксирует прямые вызовы импортированных module-level storage functions в `bot.py`, `commercial.py`, `main.py`, включая caller, API, module и count; записаны source blob SHAs.

Validator должен обнаруживать новые/удалённые caller/API pairs и изменённое число вызовов, не импортируя приложение и не открывая БД. Это статический baseline; динамические вызовы, middleware/callback transitive paths и фактические generation fences не покрыты. Тесты не запускались.


## G14 — external side-effect/event boundaries

Добавлены `docs/generation-g14-external-side-effect-audit.md` и `docs/generation-external-side-effect-manifest.json` (16 reviewed high-risk boundaries). Зафиксированы Telegram Stars invoice/pre-checkout, exact-charge cancellation/refund, payment event ingress, refund notification, reminder sends, AI provider request и чувствительные Telegram delivery paths.

Критические пробелы: AI request_id не передаётся из handler в provider adapter; provider call не имеет idempotency/correlation key; reminder worker проверяет consent/due до HTTP, но отсутствует durable generation-bound send claim и post-send result; data-bearing Telegram responses нуждаются в последнем generation fence. Payment lifecycle остаётся отдельным bounded context. Runtime/tests/Actions/DB/API не запускались.


## G15 — pure external-operation lifecycle core

Реализован pure модуль `external_operation.py` и добавлены 14 тестовых функций в `tests/test_external_operation.py`. Ядро моделирует immutable envelope/record, PRODUCT/PAYMENT/OPERATIONAL domains, claim/run/finish, lease token + fencing version, expiry, UNKNOWN и explicit evidence-based reconciliation. UNKNOWN не может автоматически получить новую lease. PAYMENT не привязывается к product generation; PRODUCT требует точный user+generation context. Проверены readback и структура; тесты не запускались.


### G15 hardening addendum

Добавлен перевод истёкшей CLAIMED/RUNNING lease в UNKNOWN без автоматического retry; verified reconciliation обязателен. Запрещена отмена in-flight/unknown операций; cancellation возможна только до запуска либо после подтверждённой retryable failure. Lease token/expiry должны быть согласованы со статусом. Финальный source SHA `1802e26b59802a3f02729f3166a5a8fcf625c2e8`, test SHA `a9f95f5c5a89eb74a88e0fe55c1102e3fee179d4`, 17 тестовых функций; не запускались.


## G16 — persistence contracts for external operations

Создан `external_operation_repository.py`: backend-neutral Repository/UoW protocols, immutable lease/audit/outbox DTOs and bounded scans. Добавлены 9 pure validation tests. `docs/generation-g16-external-operation-persistence-contract.md` defines atomic operation+audit, claim+audit, CAS+audit, expiry-to-UNKNOWN+audit, reconciliation+audit, completion+outbox; lock order; payment separation; privacy/HMAC references; SQLite/PostgreSQL parity requirements. No adapters, DDL, migrations or runtime integrations. Tests/Actions not run.


## G17 — coordinator and operation lifecycle

Добавлен pure coordinator с prepare/claim/mark-running/finish/expire/reconcile, scope fencing and audit-event handoff. PRODUCT and PAYMENT lock domains explicitly separated; scoped OPERATIONAL requires immutable context; close-saga CLOSING allowance is explicit. 9 synthetic tests added, not executed. No adapters, DDL, runtime integration or provider calls. Details: `docs/generation-g17-external-operation-coordinator.md`.


## G18 — AI/reminder generation integration map

Static map added: `docs/generation-g18-ai-reminder-integration-map.md`. AI request reservation identity is local only and currently not propagated to provider; reminder due queues are user_id/task_id-only and pre-send checks are not atomic with revoke/close. Required generation fences, stable occurrence IDs, unknown-outcome handling, settlement/delivery ordering, startup sequence and D-06 in-flight send policy are specified. No runtime code/DB/provider integration.


## G19 — product data generation map

Added `docs/generation-g19-product-data-integration-map.md`, based on static review of profile/progress, diagnostic finalization, snapshots, plans/tasks/calendar/history, reminders, expense reports, debt/savings wizards and response delivery. Confirms user_id-only ownership and missing immutable context propagation. Specifies composite-key migration, legacy quarantine, FSM binding and final response fences. No runtime changes/tests/DB.


## G20 — consolidated dependency register

Added `docs/generation-g20-dependency-ordered-implementation-register.md`: dependency-ordered Phases A–F, safe offline work, forbidden live operations pending gates, unchanged D-01–D-10 decisions, release blockers and branch state. No runtime tests/Actions/DB/API/production changes.


## G21 — unified external-operation contract harness

Added deterministic in-memory UoW fake and 6 synthetic tests for audit atomicity expectations, stale fencing, UNKNOWN queue exclusion, PAYMENT lock isolation and bounded deterministic scans. Fake is not DB concurrency proof; tests not executed. Details: `docs/generation-g21-unified-contract-harness.md`.


## G22 — legacy mapping and quarantine

Added pure conservative classifier and 9 synthetic tests. Product rows require explicit verified mapping; ambiguous/unapproved rows quarantine; payment/operational/consent evidence stay outside product-generation backfill. D-07 remains open; no real DB profiling/backfill. Details: `docs/generation-g22-legacy-mapping-quarantine.md`.


## G23 — deterministic migration batch planner

Added pure planner and 11 synthetic tests for manifest coverage, parent-first order, dependency cycles, count reconciliation, orphan quarantine and separate bounded contexts. No DB profiling/backfill; D-07/D-08 remain open. Details: `docs/generation-g23-legacy-migration-batch-planner.md`.


## G24 — table ownership coverage gaps

Static G11/G19 comparison added as Markdown and JSON. It identifies 26 manifest tables, function-label overlap for task/reminder tables, mixed AI/subscription ownership labels, missing Generation Foundation tables and runtime paths outside the function manifest. Requires a separate authoritative table-level ownership manifest before DDL/backfill. No DB access or schema changes.


## G25 — provisional table ownership manifest

Added a 34-entry logical table-level proposal covering 26 current tables and 8 new Generation Foundation tables. Each has one proposed owner class, status, key strategy and migration action. AI tables remain MIXED_QUARANTINE; payment and consent boundaries stay separate. Not owner-approved and not executable. No DB/schema/tests.


## G26 — ownership manifest validator

Added pure validator and 9 synthetic tests for function/table coverage, duplicate/missing entries, source reference counts, new foundation tables, overlap warnings and payment/mixed migration guards. Not executed; no physical schema proof. Details: `docs/generation-g26-table-ownership-validator.md`.


## G27 — cross-manifest migration scope validator

Added pure validator and 11 synthetic tests for owner-class parity, generation-parent dependency, explicit product table approval, payment/consent separation and mixed quarantine. Not executed; G25 remains provisional and D-07/D-08 remain open. Details: `docs/generation-g27-migration-scope-validator.md`.


## G28 — release evidence checklist

Added unified evidence-level and Go/No-Go checklist for adapters, journal, migration, privacy, AI/reminders, payments, backup/restore, legal and operations. D-01–D-10 remain open. No tests/Actions/DB/API/production operations.


## G29–G30 — operation journal boundaries

Reconciled lifecycle journal (generation_operations/steps/audit/outbox) vs generic external side-effect journal (external_operations/audit/notifications); updated G2 naming and G25 manifest to 37 logical tables. Added separate adapter acceptance gates and model/schema blockers. No adapters, DDL, DB access or tests.
