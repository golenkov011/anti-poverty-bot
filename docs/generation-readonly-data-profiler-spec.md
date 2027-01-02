# Generation Foundation — спецификация Read-only Data Profiler

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: спецификация + первая реализация schema-only profiler; runtime-проверка отложена до разрешённого окна.

## 1. Назначение

Read-only Data Profiler — отдельный диагностический инструмент для сбора метаданных схемы и агрегированной статистики перед миграцией legacy-данных на generation_id. Его задача — ответить, какие таблицы существуют, какие связи и ограничения объявлены, сколько строк и пользователей затронуто, где есть NULL/orphan/duplicate/timestamp anomalies и сколько строк не имеют достаточного evidence для generation mapping.

Profiler не назначает generation_id, не меняет данные, не создаёт quarantine, не удаляет строки, не исправляет consent, не запускает миграции и не обращается к Telegram/AI/внешнему deletion ledger.

Он не должен подключаться к production, Infrlo или Neon production без отдельного разрешения. Перенос старой Infrlo SQLite базы не выполняется.

## 2. Основные гарантии

1. Только read-only соединение и read-only транзакция/режим, где backend это поддерживает.
2. Никаких INSERT/UPDATE/DELETE/DDL, temporary write tables, PRAGMA изменяющих настройки или advisory lock, влияющих на приложение.
3. Никаких сетевых вызовов, Telegram API, AI provider, ledger append или отправки уведомлений.
4. Не читать значения финансовых ответов, AI prompts, тексты сообщений, имена, usernames, телефоны или секреты для формирования отчёта.
5. Собирать только схему, counts, null counts, FK anomalies, timestamp quality и безопасные агрегаты.
6. Каждая таблица классифицируется через явный allowlist; неизвестная таблица — UNKNOWN и блокирует migration Go.
7. Один и тот же неизменённый snapshot и версия правил должны давать одинаковый canonical report digest.
8. Ошибка доступа, неизвестная схема, неполная выборка или timeout должны быть явно отражены как incomplete; нельзя выдавать неполный отчёт за успешный.
9. Не сохранять database URL, password, DSN, токены и полный connection string в логах или отчёте.
10. Profiler не должен изменять поведение работающего приложения и не является доказательством runtime корректности.

## 3. Режимы работы

- schema-only: метаданные таблиц, колонок, индексов, PK/FK, triggers/views и версии backend; без подсчёта пользовательских строк.
- aggregate-profile: schema-only плюс агрегаты по утверждённому allowlist таблиц.
- dry-run-mapping-preview: только оценка доступности evidence и количества неоднозначных записей; без назначения generation_id и без вывода идентификаторов строк.

По умолчанию запускать schema-only. Aggregate-profile и mapping-preview требуют отдельного утверждения конкретного тестового источника и подтверждения read-only credentials.

## 4. Входные параметры и конфигурация

Обязательные параметры:
- backend: sqlite или postgres;
- source label: нейтральное имя источника, не содержащее секретов;
- schema allowlist;
- classification manifest version;
- profiler version/build commit;
- режим запуска;
- timeout/query budget;
- output directory, доступный только уполномоченному оператору.

Для SQLite путь к файлу задаётся явно и проверяется до открытия; открыть через URI mode=ro и включить query_only только если это не требует изменения файла/состояния. Не создавать файл, если путь отсутствует. Проверить, что файл не является production path. Учитывать WAL: безопасное чтение должно работать с согласованным snapshot; не копировать живой файл вручную.

Для PostgreSQL использовать отдельную роль с минимальными SELECT/metadata permissions и read-only transaction. Не передавать DSN через CLI arguments или environment dump. Запросить идентификатор endpoint/branch без credentials и подтвердить, что это выделенный тестовый контур. Запросы должны иметь statement_timeout и ограниченный бюджет.

Параметры, указывающие на production/Infrlo/Neon production, должны приводить к отказу до открытия соединения, пока нет отдельного explicit approval token/процедуры.

## 5. Manifest таблиц

Manifest должен быть версионируемым и содержать для каждой таблицы:
- точное имя schema.table;
- классификацию PRODUCT, CONSENT_EVIDENCE, PAYMENT, OPERATIONAL или UNKNOWN;
- primary key и candidate foreign keys;
- user ownership column, если применимо;
- timestamp columns и формат/timezone contract;
- поля, которые запрещено выбирать/экспортировать;
- агрегаты, разрешённые для подсчёта;
- evidence source и mapping policy reference;
- owner/reviewer и версию утверждения.

Не делать автоматическую классификацию только по имени таблицы. Сверить manifest с generation-callsite-inventory.md, generation-migration-matrix.md и актуальными исходниками. Любая неописанная таблица выводится как UNKNOWN; не включать её данные в пользовательский profiling.

Payment, subscription, refund, event inbox и operational journal остаются отдельными bounded contexts. Profiler может показать только наличие таблиц/схемы; подробный платёжный аудит должен иметь отдельный scope и разрешение.

## 6. Состав schema inventory

Для SQLite собрать sqlite_master metadata, PRAGMA table_info, foreign_key_list, index_list/index_info и user_version. Для PostgreSQL — information_schema/pg_catalog сведения о таблицах, колонках, constraints, indexes, views, triggers и server_version. Все запросы только read-only.

Зафиксировать:
- tables/views и тип объекта;
- column names, declared types, nullable/default metadata;
- PK/FK/unique/check constraints;
- indexes и partial index predicates;
- triggers и views, способные влиять на write/read semantics;
- schema version и backend version;
- таблицы без ожидаемого PK и неразрешённые FK.

Не извлекать defaults, если они содержат секреты или персональные значения; при сомнении маскировать.

## 7. Aggregate profiling

Для каждой утверждённой PRODUCT таблицы рассчитывать только безопасные агрегаты:
- total row count;
- count distinct user owners;
- NULL/invalid owner count;
- duplicate primary/business key count;
- orphan count по объявленным и отдельно утверждённым логическим связям;
- count rows with missing/invalid generation marker, если колонка уже существует;
- timestamp NULL count, parse-failure count, timezone-ambiguous count и min/max timestamp bucketed to day/month;
- число строк с достаточным/недостаточным/конфликтным evidence, если evidence rule может быть выражено безопасным агрегатом;
- количество cross-user relationship anomalies.

Запрещено экспортировать сами user IDs, финансовые суммы, тексты, AI prompts, Telegram IDs или значения ответов. Для диагностики отдельных конфликтов использовать локальный защищённый detail mode только после отдельного согласования; default report остаётся агрегированным.

Для больших таблиц задавать query timeout и лимит стоимости. При sampling отчёт обязан указывать sampling method, sample size и confidence limitations; sampling не может подтверждать нулевое количество аномалий и не даёт Go для миграции.

## 8. Evidence profiling

Profiler может оценить доступность evidence, но не принимать решение о назначении generation. Для каждого класса указывать counts:
- explicit generation reference present/valid/missing/conflicting;
- durable consent/opening/close evidence available/missing/ambiguous;
- immutable event linkage available/missing/ambiguous;
- timestamp evidence usable/ambiguous/invalid;
- current consent projection only;
- unknown evidence.

Current consent projection сама по себе не является историческим доказательством поколения. Timestamp не является достаточным evidence без однозначной timezone и подтверждённых границ lifecycle. Платёжная подписка не является consent evidence.

Вывод profiler — только статистика кандидатов и рисков. Решение MAPPED/QUARANTINED принимается отдельным dry-run mapping engine по утверждённому backfill protocol.

## 9. Snapshot consistency и влияние на систему

SQLite: открыть файл в read-only режиме; согласовать запуск с владельцем тестового snapshot. Если используется WAL, не удалять и не копировать sidecar files вручную. Не вызывать checkpoint/vacuum. Для стабильного результата работать с неизменяемой копией, полученной штатным backup API, либо с согласованным snapshot.

PostgreSQL: использовать read-only transaction с согласованным snapshot; не брать длительные locks, блокирующие writers. Установить statement_timeout и idle_in_transaction_session_timeout, где разрешено. Не запускать тяжёлые full-table scans на общей рабочей базе без отдельного окна и разрешения.

В отчёте указывать, snapshot immutable или live/read-consistent, время начала/окончания и ограничения конкурентных изменений. Если невозможно доказать согласованность snapshot, результат маркируется NON_AUTHORITATIVE.

## 10. Формат отчёта

Отчёт состоит из:
1. metadata: report_id, source label, backend/version, schema version, snapshot identifier, profiler version/commit, manifest version, start/end timestamps, mode;
2. schema inventory: таблицы, колонки, ограничения и индексы;
3. table classification: PRODUCT/CONSENT_EVIDENCE/PAYMENT/OPERATIONAL/UNKNOWN;
4. aggregate metrics: только разрешённые counts и buckets;
5. evidence coverage summary;
6. warnings/errors: incomplete queries, timeouts, unsupported metadata, permission gaps;
7. Go/No-Go observations, без автоматического Go approval;
8. canonical digest и подпись/контрольная сумма отчёта.

Не включать credentials, DSN, реальные пользовательские identifiers, row payloads, AI content, financial values или полные payment references.

Report status: COMPLETE, INCOMPLETE, NON_AUTHORITATIVE или FAILED. COMPLETE означает только что profiler завершил предусмотренные запросы; это не означает, что база готова к миграции.

## 11. Ошибки и остановка

Немедленно остановить профиль при:
- обнаружении production endpoint/path или неразрешённого source;
- отсутствии read-only режима/permissions;
- попытке write/DDL;
- schema drift относительно manifest;
- неизвестной таблице или неожиданной колонке с персональными данными;
- превышении query budget/timeout;
- некорректном snapshot consistency;
- попытке вывести запрещённые значения;
- несоответствии контрольной суммы/версии manifest.

Ошибку записать без чувствительных значений. Не повторять запросы бесконечно. Отчёт FAILED/INCOMPLETE не может использоваться для запуска backfill.

## 12. Приёмочные сценарии будущего инструмента

1. SQLite read-only open не создаёт отсутствующий файл.
2. Попытка открыть явно запрещённый production path отклоняется до соединения.
3. PostgreSQL read-only transaction отклоняет write/DDL.
4. Profiler не выводит DSN/password/token в логах при ошибке подключения.
5. Неизвестная таблица маркируется UNKNOWN и не профилируется по содержимому.
6. Новая колонка после manifest approval mismatch переводит отчёт в INCOMPLETE.
7. Null owner counts вычисляются без экспорта самих owners.
8. Duplicate key counts не раскрывают ключи.
9. Timestamp without timezone классифицируется как ambiguous, а не нормализуется догадкой.
10. Current consent projection не повышает evidence до durable lifecycle proof.
11. Payment/subscription tables исключены из product mapping profile.
12. Query timeout возвращает INCOMPLETE, а не нулевые counts.
13. Sampling report никогда не даёт migration Go.
14. Одинаковый snapshot и версии manifest/rules дают одинаковый canonical digest.
15. Изменение snapshot/manifest меняет digest.
16. Повторный запуск не создаёт/не меняет таблиц и файлов источника.
17. Profiler не вызывает Telegram, AI, ledger или application handlers.
18. SQLite и PostgreSQL fixtures с эквивалентной схемой дают сопоставимые агрегаты.
19. Большая таблица не запускает неограниченный запрос.
20. Ошибка чтения одного обязательного PRODUCT объекта блокирует COMPLETE.

## 13. План реализации

1. Утвердить точный manifest и schema allowlist по актуальному repository-wide audit.
2. Создать отдельный инструмент/модуль без импорта application startup и без side effects.
3. Реализовать schema-only для SQLite и PostgreSQL на synthetic fixtures.
4. Добавить тесты read-only enforcement, запретных путей, redaction и timeout.
5. Реализовать aggregate-profile на synthetic data.
6. Добавить evidence coverage counters без вывода персональных данных.
7. Добавить canonical JSON report и digest.
8. Провести static review зависимостей: ни один импорт не должен вызывать init_db, миграцию или worker startup.
9. После 1 января и отдельного разрешения выполнить runtime tests на synthetic fixtures; реальные тестовые БД профилировать только после отдельного разрешения на конкретный источник.
10. Backfill dry-run engine проектировать отдельно и не объединять его с profiler в один инструмент с write-доступом.

## 14. Текущий статус и ограничения

Первая реализация schema-only profiler добавлена в `tools/generation_profiler.py`: SQLite read-only connection с явным allowed_root и query_only guard; PostgreSQL catalog reader с проверкой read-only transaction; инвентаризация таблиц, колонок, PK/constraints, индексов, FK/trigger/view metadata; UNKNOWN/missing/column drift переводят отчёт в INCOMPLETE; digest строится по каноническому отчёту без временных полей. Синтетические SQLite fixtures и пять тестовых сценариев добавлены в `tests/test_generation_profiler.py`. Runtime tests не запускались в соответствии с ограничением до 01.01.2027; поэтому совместимость запросов с реальным драйвером PostgreSQL и все тесты пока не подтверждены. Никакие БД не открывались для profiling; row counts и фактическая схема подключённых баз не подтверждены. GitHub Actions не запускались. Production, Infrlo, Neon production, secrets и старые Infrlo SQLite данные не затрагивались.

Следующий этап: дополнить PostgreSQL synthetic fixture/contract tests, проверить SQL совместимость в разрешённом тестовом окне, затем расширить manifest точными ожидаемыми колонками после полного повторного inventory. Любой доступ к реальной базе потребует отдельного разрешения владельца.

## 15. Реализованный aggregate-only слой

В `tools/generation_profiler.py` добавлены `profile_sqlite_aggregates` и `profile_postgres_aggregates`. Они работают только при явном описании агрегатов в manifest и только на уже открытом read-only соединении/транзакции.

Поддерживаемые метрики:
- общее число строк;
- число строк с NULL в разрешённой owner-колонке;
- число различных владельцев;
- количество групп дубликатов по явно заданному candidate key;
- min/max только для явно разрешённых timestamp-колонок.

Профайлер не выбирает пользовательские значения, Telegram ID, финансовые ответы, payload, тексты или JSON. Имена колонок берутся только из manifest, проверяются по каталогу таблицы и экранируются как SQL identifiers. Если запрошенной колонки нет, возвращается `SCHEMA_MISMATCH` без частичного подсчёта по таблице. Timestamp ranges потенциально раскрывают временные границы активности, поэтому их следует включать только при обоснованной необходимости и не публиковать в открытых отчётах.

Добавлены три синтетических SQLite-теста: aggregate redaction/metrics, duplicate candidate keys и fail-closed при неизвестной колонке. Дополнительно добавлены два PostgreSQL aggregate contract-теста на fake connection: проверка набора безопасных aggregate-запросов и отказа при read-write transaction. Вместе с пятью schema-only тестами в файле сейчас десять сценариев; они не запускались из-за действующего ограничения на runtime tests до 01.01.2027.

PostgreSQL aggregate-путь реализован симметрично и покрыт двумя unit contract-тестами с fake connection; это проверяет ветвление и состав SQL на уровне контракта, но не исполняет запросы PostgreSQL. Реальный PostgreSQL fixture и драйвер не проверены. До такой проверки SQL-совместимость нельзя считать подтверждённой.


## 16. Усиление canonical aggregate report (23.12.2026)

- Aggregate-only отчёт теперь имеет report_version, backend, mode, таблицы и canonical SHA-256 digest; для PostgreSQL дополнительно указывается schema.
- Для каждой таблицы включается manifest classification, в том числе при SCHEMA_MISMATCH; отсутствие/ошибка схемы не маскируется как успешная метрика.
- Значения timestamp из PostgreSQL driver нормализуются через ISO 8601 isoformat() до построения digest. Неизвестный тип timestamp блокирует построение отчёта, а не сериализуется произвольным str().
- SQL identifier guard теперь действительно отклоняет NUL-байт; ранее проверялось буквальное сочетание символов \\x00, а не нулевой байт.
- Manifest aggregate spec отклоняет пустую owner-колонку и повторяющиеся timestamp/candidate-key колонки.
- Добавлены дополнительные тестовые сценарии (всего 14): NUL-байт в identifier; дублирующиеся поля и пустой owner. В PostgreSQL fake-connection contract проверяются версия/тип отчёта и наличие digest.
- Все тесты остаются НЕ запущенными в рамках запрета до 01.01.2027. Fake PostgreSQL contract не является проверкой SQL на реальном PostgreSQL.


### 16.1 PostgreSQL schema-only synthetic contract

Добавлен fake catalog fixture для profile_postgres: тестовый ответ pg_catalog моделирует таблицу, view, типы колонок, PK/FK constraints, unique/ordinary indexes и trigger. Проверяются classification, expected columns, read-only gate и отсутствие row-value запросов. Отдельный сценарий подтверждает отказ для read-write transaction. Synthetic contract suite теперь содержит 14 тестовых функций. Fake catalog не доказывает совместимость SQL с реальным PostgreSQL. Runtime tests не запускались.


### 16.2 Индексная семантика в schema inventory

Schema-only inventory расширен: SQLite теперь читает index_xinfo и сохраняет упорядоченные индексные колонки (включая идентификатор выражения, если имя колонки отсутствует); PostgreSQL сохраняет pg_get_indexdef и partial predicate из pg_get_expr. Это необходимо для проверки уникальности и candidate-key mapping, а не только наличия имени индекса. Синтетические проверки обновлены. Реальная PostgreSQL SQL-совместимость по-прежнему не подтверждена.


## 17. Cross-backend logical schema comparison (23.12.2026)

Добавлена функция compare_schema_profiles(sqlite_report, postgres_report). Она принимает только два schema-only отчёта, не открывает соединения и не читает строки пользовательских таблиц.

### Сравниваемые свойства
- Наличие таблиц и колонок.
- Консервативные семейства типов (например SQLite INTEGER ↔ PostgreSQL BIGINT, VARCHAR(n) ↔ character varying(n), numeric precision modifiers).
- Эффективная NOT NULL семантика с учётом того, что SQLite PRAGMA может показывать notnull=false для INTEGER PRIMARY KEY.
- Порядок колонок PK.
- Простые уникальные ключи по индексам/constraints.
- Простые FK, включая составные связи с группировкой SQLite foreign_key_list по id/seq.
- Наличие default проверяется только как boolean presence; выражения defaults не эквивалентируются автоматически.

### Явные исключения и review
- SQLite BOOLEAN affinity неотличима от NUMERIC без контракта; для таких полей предусмотрен явный logical_type_overrides mapping table -> column -> canonical family.
- Partial/expression indexes, нестандартные/quoted expression keys и неразбираемые FK definitions дают REVIEW warning, а не ложное MATCH.
- Сравнение FK включает ON DELETE/ON UPDATE (при отсутствии явного действия применяется NO ACTION); deferrability и MATCH semantics пока не нормализуются и требуют отдельного review.
- Массивы, enum, domains, generated columns, collations, deferrability и точная семантика DEFAULT expressions не нормализуются этим первым контрактом.
- Сравнение не доказывает бизнес-уникальность; оно показывает только catalog-level constraints/indexes.
- Любой неполный исходный profile добавляет PROFILE_INCOMPLETE warning; missing table/column или несовпадающий PK/тип/nullability/unique/FK — ERROR.

### Статус
- Добавлены synthetic tests на INTEGER↔BIGINT, составные PK/FK key mapping, unique key parity, тип/nullability/unique mismatch, incomplete profile, VARCHAR modifiers, явный BOOLEAN override, invalid override и partial-index warning.
- В test file сейчас 21 test functions; они не запускались.
- Реальные SQLite/PostgreSQL профили не создавались; runtime compatibility не подтверждена.
- Backfill/DDL/production/Neon не затрагивались.


В последующем уточнении comparator включает действия ON DELETE и ON UPDATE в canonical FK signature; добавлен тест, который выявляет несовпадение CASCADE vs NO ACTION. Deferrability/MATCH options остаются за пределами автоматического сравнения.


### 17.1 Foreign-key action parity

Canonical FK signature дополнена действиями ON UPDATE и ON DELETE. SQLite values берутся из foreign_key_list; PostgreSQL — из pg_get_constraintdef. Если действие не указано, обе стороны нормализуются к NO ACTION. Добавлен отдельный тест CASCADE vs NO ACTION. Deferrability и MATCH options не входят в автоматическую проверку.
