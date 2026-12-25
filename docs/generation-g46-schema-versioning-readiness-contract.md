# G46 — schema versioning and read-only readiness contract

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static design / implementation preparation only. Документ не разрешает DDL, миграцию, запуск проверок против БД, тесты, Actions или production activation.

## 1. Цель и границы

G46 задаёт единый управляемый процесс эволюции схемы SQLite и PostgreSQL, чтобы приложение не принимало частично созданную или неизвестную схему за готовую. Контракт предназначен для будущих generation lifecycle, external operations, AI accounting, consent evidence и delivery journals, но применяется как общая архитектурная основа.

Проверенная исходная реализация:
- `storage.py`: `SCHEMA_VERSION = 2` относится к JSON прогресса диагностики, а не к версии физической БД. `init_db()` создаёт таблицы и вызывает миграцию денежной схемы; SQLite и PostgreSQL используют разные проверки/операции.
- `commercial_storage.py`: `init_commercial_db()` создаёт таблицы, выполняет backfill и additive ALTER/UPDATE для нескольких таблиц. Единого физического schema registry и полного readiness gate в просмотренном коде не обнаружено.
- G45 фиксирует, что полноценная схема AI lifecycle, global accounting и generation adapters пока отсутствуют.

Это статический обзор исходников. Фактическое состояние любой БД не проверялось. Ни один SQL-запрос к Neon, Infrlo или иной БД в рамках G46 не выполнялся.

## 2. Термины и разделение версий

Нужно различать три независимых понятия:

1. **Application schema version** — целочисленная версия физической структуры БД, применённая миграциями.
2. **Migration identity** — неизменяемый ID конкретного migration artifact, например `20261223_001_add_generation_journal`; ID не переиспользуется.
3. **Payload/schema version** — версия JSON/API/domain payload, например текущая `storage.SCHEMA_VERSION = 2`. Она не должна записываться в физический schema registry как версия БД.

Версия физической схемы задаётся отдельно для каждого backend namespace (SQLite и PostgreSQL), но logical contract ID и migration sequence общие. Различия физических типов/метаданных описываются backend-specific manifests.

## 3. Реестр миграций и история применения

Предлагаемая таблица `schema_migrations` (проектная спецификация, не DDL):

| Поле | Назначение |
|---|---|
| `migration_id` | Уникальный неизменяемый ID миграции |
| `sequence_no` | Строгий возрастающий номер |
| `contract_version` | Версия logical schema contract после миграции |
| `artifact_checksum` | SHA-256 точного migration artifact |
| `manifest_checksum` | SHA-256 ожидаемого manifest для backend |
| `backend` | `sqlite` или `postgres` |
| `status` | `started`, `applied`, `failed`, `needs_review` |
| `started_at`, `applied_at` | UTC timestamps |
| `runner_version` | Версия migration runner |
| `evidence_ref` | Ссылка на безопасный журнал выполнения, без секретов и пользовательских данных |

Правила:
- записи истории неизменяемы после `applied`; исправление оформляется новой migration, не редактированием старой;
- одинаковый migration_id с другим checksum — немедленный BLOCKED / tampering-or-drift;
- пропуск sequence, неизвестная более новая версия или неизвестная миграция — BLOCKED;
- migration runner сначала записывает durable start intent, затем применяет шаги по утверждённому recovery protocol; если backend не поддерживает атомарность нужной группы DDL, каждая фаза должна иметь явный checkpoint и безопасный resume;
- отсутствие registry на старой БД не означает автоматически version 0: это состояние LEGACY_UNVERIFIED, требующее read-only профиля и отдельно утверждённой baseline procedure;
- registry не является доказательством целостности сам по себе: readiness сверяет физическую структуру с manifest.

## 4. Backend-specific manifests

Для каждой поддерживаемой версии публикуются два manifest-файла, например:
- `schema/manifests/sqlite/vN.json`;
- `schema/manifests/postgres/vN.json`.

Каждый manifest описывает ожидаемые объекты по полному имени и включает:

- таблицы и колонки: имя, логический тип, backend type, nullability, default policy;
- primary keys и уникальные ограничения (порядок колонок значим);
- foreign keys: source/target columns, update/delete action, deferrability;
- индексы: имя, уникальность, ordered columns, partial predicate/expression;
- CHECK constraints и их нормализованное выражение, если backend позволяет достоверно получить его;
- допустимые backend-specific differences;
- объектный owner domain: PRODUCT, CONSENT_EVIDENCE, PAYMENT, OPERATIONAL, MIXED_QUARANTINE;
- обязательность объекта: REQUIRED или OPTIONAL_WITH_EXPLICIT_FEATURE_FLAG;
- migration introduction version и removal version (удаление — только отдельный approved этап).

Manifest должен быть детерминированным: canonical JSON (UTF-8, стабильная сортировка ключей/объектов, без timestamps), SHA-256 checksum. Не включать фактические данные строк, user_id, Telegram IDs, secrets, DSN, prompts или provider responses.

SQLite inspector использует только read-only metadata источники (`sqlite_master`, `PRAGMA table_info`, `index_list`, `index_info`, `foreign_key_list`, `table_xinfo` при доступности). PostgreSQL inspector использует только read-only catalog/`information_schema` запросы с ограничением схемы и точными именами объектов. Оба адаптера возвращают одну нормализованную модель фактов.

## 5. Readiness checker — строго read-only

Checker не должен импортировать или вызывать `init_db()`, `init_commercial_db()`, migration runner или функции, которые могут выполнять DDL/DML.

Разрешённые действия:
1. Открыть уже существующую БД в read-only режиме.
2. Прочитать schema registry и metadata системного каталога.
3. Нормализовать фактическую схему.
4. Сравнить её с выбранным manifest.
5. Сформировать отчёт без записи в проверяемую БД.

Запрещено:
- CREATE/ALTER/DROP/REINDEX/VACUUM;
- INSERT/UPDATE/DELETE/UPSERT;
- автоматическое создание registry;
- автоматическое «исправление» недостающих колонок или индексов;
- автоматический backfill;
- автоматическое повышение schema version;
- сетевые вызовы, provider calls, Telegram sends;
- чтение/печать секретов или содержимого пользовательских строк.

Для SQLite нужен URI read-only режим (`mode=ro`) и запрет fallback на обычное подключение/создание файла. Если read-only open невозможен — результат ERROR, не попытка создать БД. Для PostgreSQL использовать роль с минимальными catalog-read правами; checker не должен получать права мигратора. В рамках G46 подключения не создавались.

## 6. Уровни результата

Checker возвращает один общий статус и список кодов:

| Статус | Значение | Разрешённое поведение приложения |
|---|---|---|
| READY | Registry и все REQUIRED объекты точно соответствуют manifest; нет неизвестных миграций/drift | Допускается переход к отдельным runtime/operational gates |
| READY_WITH_OPTIONAL_GAPS | Отсутствуют только явно optional объекты, feature flags выключены | Запуск только без соответствующих функций |
| MIGRATION_REQUIRED | Схема известна и является поддерживаемым предшественником; есть утверждённый migration path | Только контролируемое окно миграции, не обычный worker startup |
| LEGACY_UNVERIFIED | Registry отсутствует/неполон, но профиль можно прочитать | Fail closed для новых зависимых функций; требуется baseline review |
| DRIFT | Registry говорит об одной версии, физическая структура отличается | BLOCKED; никакого автоисправления |
| PARTIAL_MIGRATION | Есть started/failed migration или неполный набор объектов | BLOCKED; только forward recovery/review |
| UNKNOWN_SCHEMA | Обнаружены неизвестные таблицы/колонки/constraints или версия выше поддерживаемой | BLOCKED; ручной анализ |
| QUARANTINED | Найдены объекты с нерешённой ownership/data mapping классификацией | Зависимые функции выключены |
| ERROR | Невозможно достоверно прочитать/нормализовать metadata | Fail closed |

READY не означает, что пройдены consent, deletion replay, provider, payment, Telegram, security, legal или runtime tests. Это только schema readiness evidence.

## 7. Missing, extra и malformed structures

- Отсутствие обязательной таблицы/колонки/constraint/index — не «починить» при проверке; выдать конкретный mismatch.
- Лишняя колонка/таблица не удаляется. Неизвестный объект помечается DRIFT/UNKNOWN_SCHEMA и классифицируется отдельно.
- Совпадение имени колонки без совпадения типа/nullability/default/PK не считается соответствием.
- В SQLite сравнивать фактическую структуру, включая implicit unique indexes и FK metadata; одного списка колонок недостаточно.
- В PostgreSQL учитывать schema namespace, типы, nullability, defaults, индексы и ограничения, а не только наличие таблицы.
- Несогласованность между registry, manifest checksum и фактической структурой — BLOCKED.
- Отсутствующие строки в реестре нельзя «дописать» на основании догадки о версии.

## 8. Legacy AI tables и mixed ownership quarantine

До отдельного решения владельца сохраняются ограничения G25/G36/G45:

- `ai_usage` и `ai_requests` — MIXED_QUARANTINE: текущая структура связывает пользовательскую квоту, стоимость и request lifecycle; нельзя автоматически переносить или делить записи.
- `ai_request_reconciliation_confirmations` — сохранять как review/evidence context; нельзя удалять unresolved identity при миграции.
- `ai_consents` — mutable user_id projection; не считать её полноценным append-only consent evidence.
- частично созданные, повреждённые или неизвестные AI таблицы не достраивать эвристически и не считать пустыми;
- отсутствие одной из AI таблиц при наличии других связанных объектов означает PARTIAL/QUARANTINED, а не «чистая установка»;
- нулевое число строк не доказывает, что схема/данные безопасно мигрированы;
- backfill допускается только после read-only inventory, утверждённой ownership mapping, retention/legal decision и отдельного migration plan.

Readiness checker может сообщать число объектов и структурные несовпадения, но не выводить содержимое финансовых данных и не копировать значения строк в отчёт.

## 9. Migration ordering и recovery

Будущий migration pipeline должен соблюдать этапы:

1. **Preflight** — проверить версию приложения, backend, registry, manifest checksum, свободное место/ресурсы и поддерживаемый путь upgrade; выполнить backup/recovery prerequisite.
2. **Read-only profile** — получить object inventory и безопасную статистику; никаких изменений.
3. **Approval gate** — владелец подтверждает конкретные migration IDs, backend, target version, окно и rollback/recovery plan.
4. **Expand** — добавить новые nullable/default-safe объекты; старый код продолжает работать.
5. **Backfill** — только детерминированными ограниченными batch-ами, checkpointed и идемпотентно; неизвестные/неполные записи quarantine.
6. **Shadow validation** — сравнить counts/checksums/invariants без переключения чтения; не раскрывать персональные данные.
7. **Switch** — переключить чтение/запись после contract tests и отдельного approval.
8. **Contract** — удалять старые поля/таблицы только отдельной миграцией после периода совместимости, полного caller inventory и подтверждённого rollback window.

Rollback policy:
- до изменения данных возможен отказ от миграции без изменения схемы;
- additive expand обычно не откатывается удалением объектов, если на них уже мог записать новый код;
- после backfill/switch предпочтителен forward-fix/forward-recovery, а не destructive rollback;
- DROP/rename/type narrowing/data rewrite запрещены в обычном rollback;
- если migration outcome неизвестен, остановиться в PARTIAL_MIGRATION и сверить checkpoints; повторять только доказанно идемпотентный шаг;
- schema registry обновляется до APPLIED только после проверки всех postconditions миграции; если DDL завершился, но запись истории не завершилась, recovery сверяет фактические объекты и migration evidence, а не слепо повторяет весь скрипт.

## 10. Transaction and backend parity requirements

SQLite и PostgreSQL имеют отдельные физические manifests, но одинаковые logical invariants:
- один migration ID не может примениться дважды с разным checksum;
- миграции упорядочены и сериализованы на конкретной БД;
- неполная миграция обнаруживается после restart;
- миграции не запускаются автоматически каждым worker process;
- readiness не имеет права записи;
- неизвестная версия/дрейф блокирует зависимые операции;
- миграционные процедуры не должны содержать provider/Telegram/network calls;
- все backfill операции имеют stable cursor/checkpoint и повторяемый результат;
- SQLite и PostgreSQL contract vectors должны выдавать эквивалентный logical readiness result.

Наличие разных SQL типов (SQLite INTEGER vs PostgreSQL BIGINT/BOOLEAN и т. п.) допускается только как явно описанная backend difference, не как ослабление логического ограничения.

## 11. Proposed checker report

Отчёт должен включать:
- backend и schema namespace (без DSN/host/secret);
- detected registry version / target manifest version;
- registry checksum status;
- общий readiness status;
- mismatch codes с объектом/полем и expected vs actual metadata;
- applied/pending/failed migration IDs;
- ownership/quarantine counts;
- timestamp и checker build version.

Не включать:
- строки таблиц и персональные данные;
- финансовые суммы пользователей;
- Telegram IDs/usernames;
- prompts/answers;
- connection strings, environment values, tokens, credentials.

Пример кодов (проектные):
- `SCHEMA_REGISTRY_MISSING`
- `MIGRATION_CHECKSUM_MISMATCH`
- `MIGRATION_SEQUENCE_GAP`
- `REQUIRED_TABLE_MISSING`
- `COLUMN_TYPE_MISMATCH`
- `NULLABILITY_MISMATCH`
- `INDEX_DEFINITION_MISMATCH`
- `FOREIGN_KEY_MISMATCH`
- `UNEXPECTED_OBJECT`
- `PARTIAL_MIGRATION_DETECTED`
- `MIXED_OWNERSHIP_QUARANTINE`
- `READ_ONLY_OPEN_FAILED`

## 12. Acceptance criteria for later implementation

Эти критерии — план проверок, не выполненные тесты:

1. Readiness checker не вызывает DDL/DML даже при missing registry.
2. SQLite read-only open не создаёт отсутствующий файл.
3. PostgreSQL checker работает ролью без write privileges.
4. Изменённый checksum ранее применённой миграции блокирует readiness.
5. Пропущенная sequence и неизвестная более новая версия блокируют readiness.
6. Отсутствующая обязательная колонка/индекс/FK обнаруживается.
7. Неверный тип/nullability/default обнаруживается.
8. Лишний неизвестный объект не удаляется и переводит результат в review/drift.
9. Partial migration после искусственного crash обнаруживается и не запускается повторно вслепую.
10. Legacy schema без registry получает LEGACY_UNVERIFIED, не автоматически baseline.
11. Повреждённые/неполные AI tables получают QUARANTINED/PARTIAL, без auto-repair.
12. `ai_usage`/`ai_requests` не мигрируют без approved ownership mapping.
13. SQLite/PostgreSQL одинаково классифицируют эквивалентные logical schemas.
14. Report не содержит пользовательских строк или секретов.
15. Readiness READY не обходит отдельные product/legal/payment/release gates.

## 13. Dependencies and owner decisions

G46 не закрывает и не заменяет:
- G34 — утверждение lifecycle aggregate/state machine/procedure registry;
- D-02 — global provider budget and UNKNOWN exposure;
- D-03 — consent evidence and policy version;
- D-05 — in-flight revoke/delete semantics;
- D-08 — retention/access/deletion;
- D-09 — provider evidence and correlation;
- D-10 — delivery semantics/admin authority/audit;
- owner-approved table ownership and mixed data mapping;
- legal review of personal/financial data retention and processing.

До утверждения этих пунктов G46 остаётся спецификацией. Не создавать физические таблицы, не менять init routines, не запускать checker против реальной БД, не backfill и не переключать backend.

## 14. Следующий этап

G47 — подготовить статическую спецификацию schema manifest inventory: перечислить уже существующие таблицы из `storage.py` и `commercial_storage.py`, связать их с G25 ownership classes, разделить обязательные/условные объекты и отметить неизвестные типы/ограничения. Не объявлять manifest complete до проверки всех DDL callsites и всех backend-specific branches. Сохранить MIXED_QUARANTINE для AI tables и все текущие запреты на runtime/production действия.
