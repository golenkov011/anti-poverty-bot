# Реестр классификации таблиц для Generation Foundation

Дата статической сверки: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`

## 1. Назначение и границы

Документ фиксирует классификацию SQL-таблиц, объявленных в текущих версиях `storage.py` и `commercial_storage.py`, для последующего внедрения поколений пользовательских данных (generation fencing), миграции и read-only profiler.

Это **манифест по исходному коду**, а не снимок фактической схемы любой работающей БД. Он не подтверждает, что live SQLite/Neon содержит ровно эти таблицы и столбцы, что миграции уже применены или что нет ручных объектов, старых колонок, индексов, триггеров и дополнительных схем.

Классификация не является разрешением:
- выполнять DDL, backfill, очистку, перенос или изменение production;
- обращаться к production/Neon для инвентаризации;
- присваивать generation_id существующим строкам;
- менять retention или удалять платёжные/операционные записи;
- считать платёжные и операционные данные обезличенными.

До отдельного одобрения остаются read-only статическая работа и подготовка тестов на синтетических данных. Перед любой миграцией нужно заново сверить исходный код, схему тестового снимка и фактические данные; затем получить отдельное разрешение на конкретную операцию.

## 2. Источники и метод

Проверены:
- `storage.py`, SHA `c09a051b452123071991cea517d53b124185d91b`;
- `commercial_storage.py`, SHA `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- ранее подготовленные `docs/generation-callsite-inventory.md`, `docs/privacy-data-inventory.md` и `docs/generation-migration-matrix.md`.

В таблицы включены объекты, для которых в двух проверенных модулях найдено явное `CREATE TABLE`. Индексы перечислены только там, где их наличие важно для понимания доступа/уникальности. Внешние ключи в проверенных DDL-объявлениях не найдены; это не доказывает отсутствие внешних ключей или других объектов в live-БД.

Обозначения:
- **PRODUCT** — пользовательские финансовые/диагностические данные, планы, задачи, напоминания и продуктовая AI-активность; кандидат на generation fence.
- **CONSENT_EVIDENCE** — текущие проекции согласий/принятия условий; должны иметь отдельную историю событий и generation scope, если это будет утверждено.
- **PAYMENT** — платёжный журнал, checkout, подписки и подтверждения платежей; отдельный bounded context, не удалять автоматически вместе с продуктовым поколением.
- **OPERATIONAL** — технические блокировки и операторские подтверждения/сверки; generation scope не назначать автоматически, требуется отдельная политика.
- **UNKNOWN** — классификация не установлена; миграция запрещена до разбора.

## 3. Сводка

| Класс | Таблицы | Количество |
|---|---|---:|
| PRODUCT | user_answers, diagnostic_progress, financial_snapshots, action_tasks, task_schedule_events, action_plan_revisions, plan_diagnostic_links, user_reminders, task_reminders, ai_usage, expense_breakdowns, ai_requests | 12 |
| CONSENT_EVIDENCE | ai_consents, privacy_acceptances, terms_acceptances | 3 |
| PAYMENT | payment_intents, payments, telegram_subscription_chains, confirmed_payment_reviews, telegram_payment_events, subscriptions | 6 |
| OPERATIONAL | payment_user_locks, subscription_cancel_confirmations, payment_recovery_confirmations, ai_request_reconciliation_confirmations | 4 |
| UNKNOWN | не обнаружено среди явных CREATE TABLE этих двух модулей | 0 |
| **Всего** | | **25** |

Отсутствие UNKNOWN в текущем перечне не означает, что неизвестных таблиц нет в существующей базе: фактическая схема пока не профилировалась.

## 4. Подробный манифест

### 4.1 PRODUCT — кандидат на generation_id

| Таблица | PK / уникальный ключ | Владелец | Временные поля | Чувствительные / важные поля | Основание и направление |
|---|---|---|---|---|---|
| `user_answers` | `user_id` | `user_id` | нет | доход, необходимые/дискреционные расходы, платёж по долгам, накопления, просрочка, привычки бюджета, стабильность дохода | Основной финансовый профиль. Чтение/запись через `storage.get_user`, `save_user`, `complete_diagnostic`; включить в product generation. |
| `diagnostic_progress` | `user_id` | `user_id` | нет | `answers_json` содержит промежуточные финансовые ответы; `current_step` | Черновик диагностики. `storage.save_progress`, `get_progress`, `delete_progress`, `complete_diagnostic`. Строго привязать к поколению, чтобы старый FSM/черновик не продолжился после нового согласия. |
| `financial_snapshots` | `snapshot_id` | `user_id` | `recorded_at` | доход и баланс в копейках, debt ratio, reserve months, risk level | История финансовых расчётов. Коммерческое хранилище; generation-scoped. |
| `action_tasks` | `task_id` | `user_id` | `due_at`, `created_at`, `completed_at` | заголовок задачи, статус, schedule lock, plan_id, supersedes_task_id | Персональные действия и прогресс; generation-scoped. Дочерние напоминания/события должны проверять то же поколение. |
| `task_schedule_events` | `event_id` | `user_id` (также `task_id`) | `created_at` | прежняя/новая дата, источник изменения | История переноса задач; удаляется/читается только в контексте поколения и соответствующей задачи. |
| `action_plan_revisions` | `plan_id` | `user_id` | `created_at` | предыдущий plan_id, причина/источник, счётчики задач | История пересоздания плана; generation-scoped. |
| `plan_diagnostic_links` | `plan_id` | `user_id` | `recorded_at` | snapshot_id, доход, баланс, debt ratio, reserve, risk level | Содержит копию финансовых метрик и связь с диагностикой; generation-scoped, не считать только технической связью. |
| `user_reminders` | `user_id` | `user_id` | `next_at`, `updated_at` | включение, интервал, часовой пояс, локальное время | Пользовательские настройки/расписание; generation-scoped. Worker обязан проверять поколение непосредственно перед отправкой. |
| `task_reminders` | `task_id` | `user_id` (также `task_id`) | `next_at`, `last_sent_at` | включение напоминания | Напоминание конкретной задачи; generation-scoped, отправка только при активном поколении и открытой задаче. |
| `ai_usage` | составной: `(user_id, period)` | `user_id` | `period` (периодный ключ, не подтверждён как timestamp) | request_count, input/output tokens, cost_kopecks | Пользовательский AI-лимит/учёт расходов. Продуктовая usage-запись; поколение необходимо для изоляции лимитов и истории, retention отдельно утвердить. |
| `expense_breakdowns` | `user_id` | `user_id` | `updated_at`, `expires_at` | `data_json` — категории и суммы расходов | Сохранённая финансовая разбивка. Generation-scoped. В коде установлен 30-дневный срок для записи; фактическое выполнение cleanup не подтверждено этим манифестом. |
| `ai_requests` | `request_id` | `user_id` | `created_at`, `settled_at` | резерв, статус, токены, фактическая стоимость | Журнал AI-запросов пользователя; generation-scoped для продуктовой истории и корректного ограничения запросов. Учитывать отдельные операционные подтверждения по request_id. |

### 4.2 CONSENT_EVIDENCE — согласия и принятие условий

| Таблица | PK | Владелец | Временные поля | Чувствительные / важные поля | Текущее поведение и требование |
|---|---|---|---|---|---|
| `ai_consents` | `user_id` | `user_id` | `consented_at` | факт согласия на внешний AI | Текущая проекция, одна запись на пользователя; не является полной историей. Новое поколение не должно автоматически наследовать согласие. |
| `privacy_acceptances` | `user_id` | `user_id` | `accepted_at` | `version` | Текущая проекция согласия на обработку данных. Отзыв удаляет текущую запись; отдельный append-only журнал согласий пока не подтверждён. |
| `terms_acceptances` | `user_id` | `user_id` | `accepted_at` | `version` | Отдельное принятие условий. Сейчас отдельно отзывается/удаляется относительно privacy consent; юридическую роль и сроки хранения должен определить владелец. |

**Требование:** согласия на обработку данных, внешний AI и условия — три разные сущности. При создании нового поколения нельзя автоматически переносить старые разрешения. Для доказуемости требуется отдельный журнал событий (grant/revoke/version/digest/time/source), но его DDL и retention не утверждены и не реализованы.

### 4.3 PAYMENT — отдельный платёжный bounded context

| Таблица | PK / уникальный ключ | Владелец | Временные поля | Чувствительные / важные поля | Направление |
|---|---|---|---|---|---|
| `payment_intents` | `payload` | `user_id` | `created_at`, `checkout_claimed_at` | Telegram invoice payload, сумма, валюта, тариф, checkout_query_id | Платёжное намерение; не удалять/не переносить автоматически вместе с product generation. Нужна отдельная политика связи с generation при создании платежа. |
| `payments` | `charge_id` | `user_id` | `created_at` | Telegram charge ID, payload, сумма, валюта, тариф, статус | Подтверждённый платёжный журнал; отдельные legal retention/access rules. |
| `telegram_subscription_chains` | `initial_charge_id` | `user_id` | `starts_at`, `expires_at`, `created_at`, `updated_at` | initial/last charge IDs, invoice payload, сумма, auto_renew, state, review_reason | Цепочка Telegram Stars; не смешивать с product generation. Нужна точная связь с entitlement и жизненным циклом удаления. |
| `confirmed_payment_reviews` | `charge_id` | `user_id` | `created_at`, `resolved_at`, `expires_at` | charge ID, payload, сумма, валюта, recurring flags, причина и статус проверки | Ручная проверка подтверждённого платежа; хранить отдельно до утверждённого разрешения/retention. |
| `telegram_payment_events` | `charge_id` | `user_id` | `received_at`, `processed_at`, `expires_at` | charge ID, payload, сумма, валюта, recurring flags, failure_reason | Durable inbox событий Telegram; не удалять как пользовательскую анкету, требуется платёжная сверка и отдельный срок хранения. |
| `subscriptions` | `user_id` | `user_id` | `starts_at`, `expires_at`, `updated_at` | тариф, статус, Telegram charge IDs, auto_renew | Текущая entitlement-проекция. Подписка может сохраняться после удаления продуктовых данных; её связь с generation должна быть явно определена, а не подразумеваться. |

**Критическая граница:** платежи/подписки не являются согласием на обработку финансового профиля. Удаление продуктового поколения не должно без отдельной бизнес- и юридической политики уничтожать платёжные доказательства или автоматически отменять entitlement. В то же время сохранение этих таблиц не означает, что их текущий состав и срок хранения уже юридически одобрены.

### 4.4 OPERATIONAL — технические и операторские записи

| Таблица | PK | Владелец / связь | Временные поля | Чувствительные / важные поля | Требование |
|---|---|---|---|---|---|
| `payment_user_locks` | `user_id` | `user_id` | нет | идентификатор пользователя; техническая сериализация | Не удалять во время конкурентной платёжной операции. Уточнить lifecycle/retention; не присваивать generation_id автоматически. |
| `subscription_cancel_confirmations` | `initial_charge_id` | `user_id`, `admin_id` | `created_at` | ID пользователя/администратора, charge ID, статус подтверждения | Операторское подтверждение отмены точной цепочки. Отдельная retention/access policy. |
| `payment_recovery_confirmations` | `charge_id` | `user_id`, `admin_id` | `created_at` | ID пользователя/администратора, charge ID, auto_renew, статус | Временное подтверждение ручного восстановления платежа. Нужна безопасная очистка только после окончательного исхода и сверки. |
| `ai_request_reconciliation_confirmations` | `request_id` | косвенная связь с `ai_requests.request_id`; `admin_id` | `created_at` | admin_id, outcome, tokens, actual_cost_kopecks | Операторская сверка AI-запроса. До изменения классификации проверить точные процедуры удаления и связь с поколением. Не считать полностью обезличенной записью. |

## 5. Ключи и межтабличные связи

1. В DDL основная связь с пользователем обычно представлена столбцом `user_id`; это не означает, что во всех таблицах он является PK.
2. У дочерних сущностей ключом служит `task_id`, `request_id`, `plan_id`, `snapshot_id` или `event_id`; запросы должны ограничиваться одновременно ожидаемым `generation_id` и ключом сущности после внедрения схемы.
3. `task_schedule_events.task_id` и `task_reminders.task_id` ссылаются логически на `action_tasks.task_id`; `ai_request_reconciliation_confirmations.request_id` логически связан с `ai_requests.request_id`. В проверенных DDL нет деклараций FOREIGN KEY.
4. `plan_diagnostic_links.snapshot_id` логически связывает план с финансовым снимком; DDL не объявляет FK.
5. Платёжные таблицы имеют связи по `user_id`, payload и charge ID. Их нельзя автоматически включать в product generation без утверждённого контракта bounded context.
6. Все PK/уникальные индексы необходимо пересмотреть при добавлении `generation_id`: например, текущий PK `user_answers.user_id` и `expense_breakdowns.user_id` не позволит одновременно хранить строки нескольких поколений. Нужна безопасная стратегия составного ключа или отдельного surrogate key.

## 6. Временные поля и retention

- Наличие `created_at`, `updated_at`, `expires_at` или `period` не доказывает, что автоматическая очистка реализована.
- По ранее выполненному статическому аудиту, явно установлен 30-дневный срок для `expense_breakdowns`; другие сроки не следует выводить из имён колонок.
- Платёжные события, reviews, refund_pending, подписки и операторские подтверждения могут требовать хранения для сверки; фактические сроки и основания пока не утверждены.
- `user_answers`, `diagnostic_progress`, snapshots, планы, задачи, AI usage/requests и согласия требуют отдельной политики удаления/архивирования.
- Backup может восстановить ранее удалённые данные. До внедрения независимого deletion ledger и обязательного replay restore не считается безопасным с точки зрения устойчивого удаления.

## 7. SQLite / PostgreSQL и неопределённости схемы

- `storage.py` явно объявляет две таблицы; `commercial_storage.py` — 23 таблицы.
- Типы в SQLite и PostgreSQL не полностью одинаковы: например, идентификаторы пользователя в SQLite могут быть INTEGER, а в PostgreSQL BIGINT; boolean-поля могут представляться INTEGER/BOOLEAN. Профайлер должен сохранять фактический тип, nullable, default, PK, индексы и уникальность отдельно по каждому backend.
- В таблицах коммерческого хранилища DDL использует BIGINT/TEXT/INTEGER в SQL-строках; перед выводом о live SQLite affinity или PostgreSQL column type требуется читать фактический каталог БД.
- Текущий код может содержать additive migrations, backfill statements и runtime-created indexes, не сводимые к одному CREATE TABLE. Полный каталог должен учитывать все миграционные ALTER/CREATE INDEX и неизвестные объекты.
- `payment_user_locks` и другие операционные таблицы могут иметь намеренно долгий срок жизни; не удалять записи по возрасту без проверки активных операций.
- Никакая строка в этом документе не подтверждает наличие данных или отсутствие данных в любой БД.

## 8. Обязательные поля будущего profiler

Для каждой обнаруженной live-таблицы profiler должен собирать read-only:
- schema/table name, backend и идентификатор снимка;
- полный список колонок: ordinal, имя, тип, nullable, default;
- PK, unique constraints/indexes, обычные индексы;
- FK, triggers, views и другие относящиеся к таблице объекты;
- приблизительное/точное число строк в отдельном явно выбранном режиме;
- наличие NULL по ключевым полям, дубли по предполагаемым ключам;
- минимальные/максимальные даты только для разрешённых timestamp-полей;
- покрытие user_id и долю строк без владельца;
- классификацию и степень уверенности отдельно от сырых фактов;
- безопасный агрегированный отчёт без вывода Telegram IDs, charge IDs, payload, финансовых значений, текстов анкет или JSON-содержимого.

Profiler не должен выполнять UPDATE/INSERT/DELETE/DDL, не должен менять настройки БД и не должен автоматически присваивать generation_id.

## 9. Условия допуска к backfill

Backfill запрещён, пока не выполнено всё перечисленное:
1. Владелец утвердил классификацию PAYMENT/OPERATIONAL/CONSENT_EVIDENCE и правила их границ.
2. Read-only profiler реализован и проверен на синтетических SQLite/PostgreSQL fixtures.
3. Фактическая схема выбранной тестовой БД сверена с manifest и все расхождения разобраны.
4. Сформирована карта legacy-пользователей и доказательств принадлежности к поколению; неоднозначные строки карантинируются, а не назначаются автоматически.
5. Утверждены ключи, уникальность, индексы, FK и порядок транзакционной миграции.
6. Есть проверенные rollback/restore и deletion-ledger replay процедуры.
7. Подготовлены fault-injection и contract tests; их результаты получены в разрешённой тестовой среде.
8. Есть отдельное разрешение на конкретный backfill/DDL. Само наличие этого документа таким разрешением не является.

## 10. Следующий безопасный шаг

Следующий шаг — дополнить PostgreSQL synthetic fixture/contract tests и расширить manifest точными ожидаемыми колонками после полного повторного inventory. SQLite synthetic tests уже подготовлены, но не запускались. Профайлер не подключался к Neon/production. После этого отдельно проверить неизвестные таблицы, неожиданные колонки, нестандартные PK, FK/trigger, дубликаты ключей и расхождения SQLite/PostgreSQL.

## 11. Статус проверки

- Таблицы, перечисленные здесь: 25 явных CREATE TABLE в двух проверенных исходных модулях.
- Схема live-БД: не проверялась.
- Profiler: первая реализация schema-only и aggregate-only добавлена в `tools/generation_profiler.py`; runtime tests и подключение к БД не выполнялись.
- Backfill / DDL / data migration: не выполнялись.
- Runtime tests и GitHub Actions: не запускались.
- Production, Infrlo, Neon production, секреты и настройки сервисов: не изменялись.


### 12. Профайлер: дополнительное усиление 23.12.2026

Ветка содержит canonical aggregate report с версией, backend, классификацией таблиц и digest; timestamp-значения драйвера нормализуются перед сериализацией. Усилена валидация manifest identifiers (включая NUL byte), пустых owner-колонок и дублирующихся candidate/timestamp полей. Для PostgreSQL добавлен synthetic fake-catalog contract schema-only, покрывающий таблицу/view, типы колонок, PK/FK constraints, индексы, trigger и read-only guard. Всего в тестовом файле 14 тестовых функций; они не запускались. Реальная PostgreSQL совместимость и live schema не подтверждены.


### 13. Индексная семантика профайлера

В schema-only отчёте индекс описывается не только именем/флагами unique/partial: SQLite добавляет упорядоченные элементы из PRAGMA index_xinfo, PostgreSQL — pg_get_indexdef и partial predicate. Это позволяет отдельно анализировать состав индексов и потенциальные candidate keys при подготовке generation_id миграции. Наличие индекса само по себе не подтверждает бизнес-уникальность; решение остаётся за отдельным mapping/constraint review.


### 14. Cross-backend logical schema comparison

Добавлен schema-only comparator для SQLite/PostgreSQL профилей. Он сравнивает наличие таблиц/колонок, нормализованные семейства типов, effective NOT NULL, PK order, простые unique keys и составные FK. SQLite INTEGER и PostgreSQL BIGINT сопоставляются как INTEGER family; типы с precision/length modifiers нормализуются. Для неоднозначных типов (например, SQLite INTEGER vs PostgreSQL BOOLEAN) требуется явный logical_type_overrides mapping, без автоматического угадывания. Partial/expression indexes и неполные профили не дают ложного MATCH, а переводят результат в REVIEW. Тестовый файл содержит 21 функцию; ни одна не запускалась. Это статическое расширение не разрешает DDL/backfill.
