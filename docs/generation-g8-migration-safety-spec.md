# G8 — спецификация безопасной миграции SQLite/PostgreSQL

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: design-only. Базы не подключались, профилирование, DDL, backfill, runtime-тесты и переключения не выполнялись.

## 1. Назначение и ограничения

G8 переводит карты G6/G7 и существующую migration matrix в пошаговый протокол миграции generation-aware данных. Это спецификация, а не исполняемый миграционный скрипт и не разрешение на изменение среды.

Сохраняются действующие запреты: не читать/изменять production, Infrlo production или Neon production; не переносить старую Infrlo SQLite; не считать БД пустой; не включать PostgreSQL в production; не менять платежные данные без отдельной retention policy; не запускать runtime tests/Actions до разрешённого окна; не удалять и не сокращать согласованную функциональность.

## 2. Доказательная база и пределы

Основа: generation-g6-product-integration-map.md, generation-g7-test-coverage-matrix.md, generation-migration-matrix.md, generation-table-classification-manifest.md, SQLite/PostgreSQL adapter designs, storage.py и commercial_storage.py на текущей ветке.

Это статический анализ исходников. Он не подтверждает фактическую схему/данные работающих БД, наличие резервных копий, отсутствие дополнительных объектов, row counts, live constraints или реальную совместимость драйверов.

## 3. Этапы миграции и gates

### M0 — фиксация исходников
- Зафиксировать точный commit SHA и ветку migration release.
- Повторно проверить все SQL, динамические запросы, joins, upserts, deletes, handlers, FSM, workers и фоновые jobs.
- Сформировать manifest: таблица, класс данных, владелец, generation policy, PK/unique, parent-child связи, retention, backfill, rollback и тесты.
- Любое изменение source после аудита возвращает затронутые объекты на повторную классификацию.

Gate M0: source SHA и manifest согласованы; неизвестные объекты и callsites отсутствуют в пределах релизного scope.

### M1 — read-only профиль отдельной тестовой копии
Только после отдельного разрешения на конкретный тестовый источник. Использовать read-only credentials/transaction и запретить создание файлов/схем.

Собирать только метаданные и агрегаты: версии движка и схемы; таблицы/столбцы/типы/nullability; PK, unique, indexes, FK, triggers; row counts и distinct owner counts; null/duplicate/orphan/cross-owner counts; безопасные финансовые агрегаты и контрольные суммы. Не выгружать персональные строки и не писать чувствительные значения в логи.

SQLite открывать read-only (например, mode=ro); PostgreSQL — read-only transaction с минимальными правами. Production DSN запрещён.

Gate M1: подтверждён тестовый источник; профиль сохранён; все аномалии разобраны или помещены в quarantine с владельцем решения.

### M2 — expand-only schema
Только на disposable/test DB:
1. Создать generation и operation journal tables.
2. Добавить nullable generation_id и временные индексы к PRODUCT tables.
3. Добавить составные ownership constraints для parent-child связей.
4. Не менять существующие PK, не удалять колонки/индексы и не переключать приложение.
5. Версионировать миграцию; задать preconditions, postconditions и rollback.
6. Повторный запуск должен быть идемпотентным.

Существующие user-only ключи (например, user_answers, diagnostic_progress, user_reminders, expense_breakdowns) не поддерживают несколько поколений простым добавлением nullable column. Key transition требует отдельной миграции PK/unique/FK и всех callsites.

Gate M2: ожидаемый schema diff; повторный запуск безопасен; старый путь приложения продолжает работать на тестовой копии; rollback expand проверен.

### M3 — deterministic legacy mapping/backfill
- Утвердить: legacy rows получают специальный legacy generation только при однозначном mapping; иначе quarantine. Старое согласие автоматически действующим не считать.
- Определить однозначный owner и generation mapping для каждой строки.
- Выполнять parent-first bounded batches с durable checkpoint и идемпотентным ключом.
- Не угадывать по датам, не создавать consent, не переносить между пользователями.
- Ambiguous/orphan/corrupt rows не исправлять автоматически.
- Повтор после остановки продолжает с checkpoint без дублей.
- Не затрагивать PAYMENT и OPERATIONAL без отдельной policy.

Postconditions: 0 product rows с NULL generation_id; 0 owner/generation mismatch; 0 необъяснённых orphans; 0 duplicate natural keys внутри generation; сверены row counts и финансовые агрегаты/контрольные суммы; quarantine имеет reason и безопасный reference без чувствительных данных.

Gate M3: каждая строка перенесена однозначно либо явно quarantined; агрегаты и повторяемость подтверждены.

### M4 — dual-read / shadow validation
Только в тестовой среде: сравнить legacy и generation-aware результаты без двойной записи. Проверить диагностику, планы, задачи, историю, TTL, FSM, reminders, AI и payment boundary. Неожиданное расхождение блокирует продвижение.

Gate M4: расхождения объяснены; G7 contract/race tests прошли на обоих backend.

### M5 — key/constraint cutover
Только после backfill evidence и отдельного approval:
- NOT NULL для generation_id;
- generation-aware PK/unique keys и ownership FK;
- индексы под реальные запросы;
- переключение всех callsites в одном согласованном release;
- запрет legacy fallback при отсутствии context.

Gate M5: схема и приложение используют один generation contract; полный regression и concurrency suite прошёл.

### M6 — rollback rehearsal and recovery
Rollback не должен воскрешать удалённые данные или согласия. Перед cutover требуется независимый backup тестовой БД, restore в отдельную disposable target, deletion-ledger/tombstone replay до запуска workers, повторяемость replay, reconcile всех unknown external outcomes.

Если старый backup способен восстановить удалённые данные, нельзя делать слепой restore: использовать restore-with-replay или forward-fix.

Gate M6: restore и deletion replay повторены успешно; неизвестные внешние операции получили reconcile/review outcome.

## 4. SQLite/PostgreSQL — различия, требующие реальных тестов

| Область | SQLite | PostgreSQL | Проверка |
|---|---|---|---|
| Write serialization | BEGIN IMMEDIATE | persistent per-user mutex + row locks | конкурентные тесты на реальных backend |
| UUID | canonical TEXT | UUID или единый TEXT contract | round-trip/equality |
| Типы | affinity/dynamic typing | строгие типы | границы и overflow |
| Boolean | INTEGER 0/1 | BOOL | одинаковая семантика |
| timestamps | UTC ISO-8601 TEXT | текущий контракт UTC ISO-8601 TEXT | сортировка/timezone |
| upsert/conflict | SQLite semantics | ON CONFLICT | одинаковые outcomes/rowcounts |
| FK | enforcement на каждом connection | enforced constraints | negative tests |
| transaction errors | SQLITE_BUSY/LOCKED | SQLSTATE | rollback/retry без дублей |
| schema introspection | sqlite_master/PRAGMA | information_schema/pg_catalog | обнаружение неизвестных объектов |

Общий placeholder replacement и fake connection не доказывают переносимость SQL.

## 5. Классы данных и особые случаи

- PRODUCT: generation scope для каждой строки и каждого CRUD/join/worker.
- CONSENT_EVIDENCE: append-only доказательная модель; новое поколение не наследует согласия.
- PAYMENT: отдельный bounded context; charge history, refunds, subscriptions и pending checkout не удалять вместе с product generation без утверждённой policy.
- OPERATIONAL: locks, confirmations и reconciliation не переносить/не удалять автоматически.
- ai_usage: персональные quota/history generation-scoped; global monthly provider spend остаётся сервисным агрегатом и не сбрасывается при новом поколении.

## 6. Решения, блокирующие destructive activation

Не утверждены: deletion ledger provider/region; integrity/HMAC key custody и rotation; consent evidence retention; payment/pending checkout policy; AI in-flight cost/data policy; reminder unknown-send policy; backup/restore ownership и deletion replay; судьба legacy rows/quarantine; конкретный test DB source; отдельные разрешения на read-only profile, DDL, backfill и cutover.

Отсутствие решения означает fail-closed, а не подразумеваемое согласие.

## 7. Release evidence pack

До Go/No-Go должны существовать: source SHA и schema manifest; before/after schema profile; migration run IDs/checkpoints; sanitized aggregate report; quarantine counts/reasons; row counts and checksums; SQLite/PostgreSQL contract results; deterministic race results; stale-context FSM/reminder/AI tests; backup/restore + deletion replay evidence; rollback/forward-recovery runbook; явные owner approvals по legal/payment/retention/key custody/target environment.

## 8. Реестр статуса на 23.12.2026

| Вопрос | Статус |
|---|---|
| Реальный профиль тестовых DB | не выполнен; источник/разрешение не определены |
| Legacy mapping/backfill | не выполнены; policy требует утверждения |
| Deletion ledger provider/region | не выбран |
| HMAC/integrity key custody | не утверждено |
| Consent evidence retention | не утверждено |
| Payment/pending checkout retention | открыто |
| AI/reminder unknown outcome policy | описана частично; не утверждена |
| Backup/restore deletion replay | не реализовано и не проверено |
| Production activation | запрещено без отдельного approval |

## 9. Критерии завершения G8

G8 завершён как спецификация, когда определены M0–M6, gates/pre/postconditions/rollback, backend-specific checks, классы данных, backfill/quarantine/reconciliation/restore invariants и открытые owner decisions. Это не означает, что миграция, профилирование, тестирование или cutover выполнены.

## 10. Фактически выполнено

Подготовлена только спецификация G8. Runtime Python, DDL, базы, Infrlo, Neon, production и secrets не менялись/не читались. Тесты и GitHub Actions не запускались. PR/merge workflow не изменялся.
