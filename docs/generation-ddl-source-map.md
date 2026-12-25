# Карта DDL и влияния generation_id

Дата статического аудита: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Назначение: точная карта DDL, объявленного в исходниках `storage.py` и `commercial_storage.py`, и перечень рисков будущего добавления `generation_id`.

> Это source-level карта, а не отчёт о live-схеме. Фактические SQLite/PostgreSQL каталоги не читались. Никакой DDL, backfill или миграция не выполнялись.

## 1. Источники и границы

- `storage.py`: `_sqlite_create_user_table()`, PostgreSQL DDL внутри `init_db()`, DDL `diagnostic_progress`, legacy money migrations.
- `commercial_storage.py`: список `CREATE TABLE IF NOT EXISTS` в `init_commercial_db()`, последующие additive migrations и индексы.
- Объявленные таблицы: 2 в `storage.py` + 23 в `commercial_storage.py` = 25.
- Все перечисленные ниже столбцы — только то, что видно в исходных DDL и явно добавляемых миграциях. Это не гарантирует, что старая или реальная БД уже имеет ровно такую схему.

## 2. Таблицы базового хранилища

### 2.1 `user_answers`

**SQLite initial DDL**
- `user_id INTEGER PRIMARY KEY`
- `income_kopecks INTEGER NOT NULL DEFAULT 0`
- `essential_expenses_kopecks INTEGER NOT NULL DEFAULT 0`
- `discretionary_expenses_kopecks INTEGER NOT NULL DEFAULT 0`
- `debt_payment_kopecks INTEGER NOT NULL DEFAULT 0`
- `savings_kopecks INTEGER NOT NULL DEFAULT 0`
- `has_overdue INTEGER NOT NULL DEFAULT 0`
- `tracks_expenses INTEGER NOT NULL DEFAULT 0`
- `has_budget INTEGER NOT NULL DEFAULT 0`
- `impulse_spending INTEGER NOT NULL DEFAULT 0`
- `income_stability TEXT NOT NULL DEFAULT 'stable'`
- `current_step TEXT NOT NULL DEFAULT 'start'`

**PostgreSQL initial DDL**
- `user_id BIGINT PRIMARY KEY`
- Пять денежных полей `*_kopecks BIGINT NOT NULL DEFAULT 0`
- Четыре булевых поля `BOOLEAN NOT NULL DEFAULT FALSE`
- `income_stability TEXT NOT NULL DEFAULT 'stable'`
- `current_step TEXT NOT NULL DEFAULT 'start'`

**Миграционный контекст:** код поддерживает legacy ruble-поля и при явном `ALLOW_LEGACY_MONEY_MIGRATION=1` переводит их в копейки. SQLite пересоздаёт таблицу после проверок дополнительных объектов; PostgreSQL переименовывает денежные колонки и меняет типы/default/nullability. Это отдельная существующая миграция, её нельзя смешивать с generation migration.

**Generation impact:** текущий PK — `user_id`. Чтобы хранить несколько поколений одного Telegram-пользователя, потребуется новая модель ключа (например, surrogate PK или составной ключ), согласованная со всеми запросами и upsert. Простое добавление `generation_id NOT NULL` не решит конфликт PK.

### 2.2 `diagnostic_progress`

- SQLite: `user_id INTEGER PRIMARY KEY, answers_json TEXT NOT NULL, current_step TEXT NOT NULL`.
- PostgreSQL: `user_id BIGINT PRIMARY KEY, answers_json TEXT NOT NULL, current_step TEXT NOT NULL`.

**Generation impact:** PK `user_id`; JSON содержит черновые ответы и метаданные шага. Нужно generation-scope для чтения/записи/удаления и согласованное изменение ключа. Нельзя считать JSON безопасным или переносить его в новое поколение автоматически.

## 3. Таблицы commercial_storage.py — точные исходные столбцы

Типы ниже воспроизводят SQL-объявления кода. Коммерческие CREATE TABLE statements общие для обоих backend: в них написаны `BIGINT`, `INTEGER`, `TEXT`; фактическая SQLite affinity и фактические типы PostgreSQL должны подтверждаться отдельным read-only профилем.

### 3.1 PAYMENT — отдельный bounded context

| Таблица | Первичный ключ | Поля (после PK) |
|---|---|---|
| `payment_intents` | `payload TEXT` | `user_id BIGINT NOT NULL`; `plan TEXT NOT NULL`; `currency TEXT NOT NULL`; `amount BIGINT NOT NULL`; `status TEXT NOT NULL`; `created_at TEXT NOT NULL`; `checkout_claimed_at TEXT`; `checkout_query_id TEXT` |
| `payments` | `charge_id TEXT` | `payload TEXT NOT NULL`; `user_id BIGINT NOT NULL`; `plan TEXT NOT NULL`; `currency TEXT NOT NULL`; `amount BIGINT NOT NULL`; `status TEXT NOT NULL DEFAULT 'paid'`; `created_at TEXT NOT NULL` |
| `telegram_subscription_chains` | `initial_charge_id TEXT` | `user_id BIGINT NOT NULL`; `invoice_payload TEXT NOT NULL`; `plan TEXT NOT NULL`; `currency TEXT NOT NULL`; `amount BIGINT NOT NULL`; `last_charge_id TEXT NOT NULL`; `starts_at TEXT NOT NULL`; `expires_at TEXT`; `auto_renew TEXT NOT NULL DEFAULT 'unknown'`; `state TEXT NOT NULL DEFAULT 'unknown'`; `review_reason TEXT`; `created_at TEXT NOT NULL`; `updated_at TEXT NOT NULL` |
| `confirmed_payment_reviews` | `charge_id TEXT` | `user_id BIGINT NOT NULL`; `payload TEXT NOT NULL`; `currency TEXT NOT NULL`; `amount BIGINT NOT NULL`; `is_recurring INTEGER NOT NULL`; `is_first_recurring INTEGER`; `expires_at TEXT`; `reason TEXT NOT NULL`; `status TEXT NOT NULL DEFAULT 'needs_review'`; `created_at TEXT NOT NULL`; `resolved_at TEXT` |
| `telegram_payment_events` | `charge_id TEXT` | `user_id BIGINT NOT NULL`; `payload TEXT NOT NULL`; `currency TEXT NOT NULL`; `amount BIGINT NOT NULL`; `is_recurring INTEGER NOT NULL`; `is_first_recurring INTEGER`; `expires_at TEXT`; `status TEXT NOT NULL DEFAULT 'received'`; `failure_reason TEXT`; `received_at TEXT NOT NULL`; `processed_at TEXT` |
| `subscriptions` | `user_id BIGINT` | `plan TEXT NOT NULL`; `status TEXT NOT NULL`; `starts_at TEXT NOT NULL`; `expires_at TEXT NOT NULL`; `telegram_charge_id TEXT NOT NULL`; `auto_renew INTEGER NOT NULL DEFAULT 1`; `last_payment_charge_id TEXT NOT NULL DEFAULT ''`; `updated_at TEXT NOT NULL` |

### 3.2 PRODUCT — пользовательские данные и история

| Таблица | Первичный ключ | Поля (после PK) |
|---|---|---|
| `ai_usage` | составной: `user_id BIGINT, period TEXT` | `request_count BIGINT NOT NULL`; `input_tokens BIGINT NOT NULL DEFAULT 0`; `output_tokens BIGINT NOT NULL DEFAULT 0`; `cost_kopecks BIGINT NOT NULL DEFAULT 0` |
| `financial_snapshots` | `snapshot_id TEXT` | `user_id BIGINT NOT NULL`; `recorded_at TEXT NOT NULL`; `income_kopecks BIGINT NOT NULL`; `balance_kopecks BIGINT NOT NULL`; `debt_ratio TEXT`; `reserve_months TEXT`; `risk_level TEXT NOT NULL` |
| `action_tasks` | `task_id TEXT` | `user_id BIGINT NOT NULL`; `title TEXT NOT NULL`; `due_at TEXT NOT NULL`; `status TEXT NOT NULL`; `created_at TEXT NOT NULL`; `completed_at TEXT`; `schedule_locked INTEGER NOT NULL DEFAULT 0`; `plan_id TEXT NOT NULL DEFAULT ''`; `supersedes_task_id TEXT` |
| `task_schedule_events` | `event_id TEXT` | `task_id TEXT NOT NULL`; `user_id BIGINT NOT NULL`; `old_due_at TEXT NOT NULL`; `new_due_at TEXT NOT NULL`; `source TEXT NOT NULL`; `created_at TEXT NOT NULL` |
| `action_plan_revisions` | `plan_id TEXT` | `user_id BIGINT NOT NULL`; `previous_plan_id TEXT`; `source TEXT NOT NULL`; `created_at TEXT NOT NULL`; `previous_open_count BIGINT NOT NULL DEFAULT 0`; `previous_done_count BIGINT NOT NULL DEFAULT 0`; `new_task_count BIGINT NOT NULL DEFAULT 0` |
| `plan_diagnostic_links` | `plan_id TEXT` | `user_id BIGINT NOT NULL`; `snapshot_id TEXT NOT NULL`; `recorded_at TEXT NOT NULL`; `income_kopecks BIGINT NOT NULL`; `balance_kopecks BIGINT NOT NULL`; `debt_ratio TEXT`; `reserve_months TEXT`; `risk_level TEXT NOT NULL` |
| `user_reminders` | `user_id BIGINT` | `enabled INTEGER NOT NULL`; `next_at TEXT NOT NULL`; `updated_at TEXT NOT NULL`; `interval_hours INTEGER NOT NULL DEFAULT 24`; `timezone_name TEXT NOT NULL DEFAULT 'UTC'`; `daily_time TEXT NOT NULL DEFAULT '09:00'` |
| `task_reminders` | `task_id TEXT` | `user_id BIGINT NOT NULL`; `enabled INTEGER NOT NULL`; `next_at TEXT NOT NULL`; `last_sent_at TEXT` |
| `expense_breakdowns` | `user_id BIGINT` | `data_json TEXT NOT NULL`; `updated_at TEXT NOT NULL`; `expires_at TEXT NOT NULL` |
| `ai_requests` | `request_id TEXT` | `user_id BIGINT NOT NULL`; `period TEXT NOT NULL`; `reserve_kopecks BIGINT NOT NULL`; `status TEXT NOT NULL`; `created_at TEXT NOT NULL`; `settled_at TEXT`; `input_tokens BIGINT NOT NULL DEFAULT 0`; `output_tokens BIGINT NOT NULL DEFAULT 0`; `actual_cost_kopecks BIGINT` |

### 3.3 CONSENT_EVIDENCE — текущие проекции согласий

| Таблица | Первичный ключ | Поля (после PK) |
|---|---|---|
| `ai_consents` | `user_id BIGINT` | `consented_at TEXT NOT NULL` |
| `privacy_acceptances` | `user_id BIGINT` | `accepted_at TEXT NOT NULL`; `version TEXT NOT NULL` |
| `terms_acceptances` | `user_id BIGINT` | `accepted_at TEXT NOT NULL`; `version TEXT NOT NULL` |

Эти таблицы — текущие состояния, не append-only история grant/revoke. Нельзя использовать их как полное доказательство lifecycle или автоматически наследовать согласия новым поколением.

### 3.4 OPERATIONAL — служебные/операторские записи

| Таблица | Первичный ключ | Поля (после PK) |
|---|---|---|
| `payment_user_locks` | `user_id BIGINT` | нет |
| `subscription_cancel_confirmations` | `initial_charge_id TEXT` | `user_id BIGINT NOT NULL`; `admin_id BIGINT NOT NULL`; `created_at TEXT NOT NULL`; `status TEXT NOT NULL DEFAULT 'pending'` |
| `payment_recovery_confirmations` | `charge_id TEXT` | `user_id BIGINT NOT NULL`; `admin_id BIGINT NOT NULL`; `auto_renew INTEGER`; `created_at TEXT NOT NULL`; `status TEXT NOT NULL DEFAULT 'pending'` |
| `ai_request_reconciliation_confirmations` | `request_id TEXT` | `admin_id BIGINT NOT NULL`; `created_at TEXT NOT NULL`; `status TEXT NOT NULL DEFAULT 'pending'`; `outcome TEXT`; `input_tokens BIGINT`; `output_tokens BIGINT`; `actual_cost_kopecks BIGINT` |

## 4. Индексы и additive migrations в commercial_storage.py

### Индексы, создаваемые явно

- `idx_subscription_chains_user_state`: `telegram_subscription_chains(user_id,state)`.
- `idx_subscription_chains_user_payload`: `telegram_subscription_chains(user_id,invoice_payload)`.
- `idx_subscription_chains_last_charge`: `telegram_subscription_chains(last_charge_id)`.
- `idx_telegram_payment_events_status_received`: `telegram_payment_events(status,received_at)`.
- `idx_task_schedule_events_user_task`: `task_schedule_events(user_id,task_id,created_at)`.
- `idx_action_plan_revisions_previous`: UNIQUE partial index на `action_plan_revisions(previous_plan_id)`, только когда `previous_plan_id IS NOT NULL`.
- `idx_plan_diagnostic_links_user`: `plan_diagnostic_links(user_id,recorded_at)`.
- `idx_task_reminders_due`: `task_reminders(enabled,next_at)`.
- Additive: `idx_action_tasks_supersedes` — UNIQUE partial index на `action_tasks(supersedes_task_id)`, только когда поле не NULL.

### Условные ALTER TABLE, выявленные в исходнике

- `action_tasks.schedule_locked INTEGER NOT NULL DEFAULT 0`.
- `action_tasks.plan_id TEXT NOT NULL DEFAULT ''`.
- `action_tasks.supersedes_task_id TEXT`.
- `user_reminders.interval_hours INTEGER NOT NULL DEFAULT 24`.
- `user_reminders.timezone_name TEXT NOT NULL DEFAULT 'UTC'`.
- `user_reminders.daily_time TEXT NOT NULL DEFAULT '09:00'`.
- `payment_recovery_confirmations.user_id BIGINT` (условно добавляется nullable; исходный CREATE уже содержит NOT NULL).
- `payment_recovery_confirmations.auto_renew INTEGER`.
- `payment_intents.checkout_claimed_at TEXT`.
- `payment_intents.checkout_query_id TEXT`.
- `subscriptions.auto_renew INTEGER NOT NULL DEFAULT 1`.
- `subscriptions.last_payment_charge_id TEXT NOT NULL DEFAULT ''`.
- `payments.status TEXT NOT NULL DEFAULT 'paid'`.
- `ai_usage.input_tokens BIGINT NOT NULL DEFAULT 0`.
- `ai_usage.output_tokens BIGINT NOT NULL DEFAULT 0`.
- `ai_usage.cost_kopecks BIGINT NOT NULL DEFAULT 0`.

Код также backfill-ит `task_reminders` для open tasks и `action_tasks.plan_id` для legacy rows. Эти операции меняют данные; они не запускались в ходе текущего аудита.

## 5. FK и логические связи

В проверенных CREATE TABLE statements деклараций `FOREIGN KEY` нет. Есть логические связи, которые приложение использует по совпадающим идентификаторам:

- `task_schedule_events.task_id` и `task_reminders.task_id` → `action_tasks.task_id`.
- `plan_diagnostic_links.snapshot_id` → `financial_snapshots.snapshot_id`.
- `ai_request_reconciliation_confirmations.request_id` → `ai_requests.request_id`.
- Платёжные таблицы связываются по `user_id`, payload и charge IDs.
- `subscriptions.telegram_charge_id` и `last_payment_charge_id` имеют разный смысл: исходный charge для управления recurring billing и последний charge для учёта entitlement.

Логическая связь не равна декларативному FK. Перед изменением ключей нужно найти и проверить все запросы, join, cleanup, reconciliation и worker paths.

## 6. Карта generation_id impact

| Класс | Таблицы | Ключевая проблема | Предварительное направление |
|---|---|---|---|
| PRODUCT | `user_answers`, `diagnostic_progress`, `expense_breakdowns`, `user_reminders` | PK = `user_id`; несколько поколений одновременно невозможны | Составной ключ либо новый surrogate key; generation fence во всех CRUD/upsert |
| PRODUCT | `ai_usage` | Составной PK `(user_id, period)`; персональные лимиты сейчас не разделены по поколениям | Включить generation в персональную quota projection; глобальный месячный бюджет сервиса оставить отдельным агрегатом |
| PRODUCT | `financial_snapshots`, `action_tasks`, `task_schedule_events`, `action_plan_revisions`, `plan_diagnostic_links`, `task_reminders`, `ai_requests` | PK сущности не кодирует generation; дочерние связи логические | Добавить generation ownership и generation-aware unique/index/join; проверить связь task/request/plan/snapshot |
| CONSENT_EVIDENCE | `ai_consents`, `privacy_acceptances`, `terms_acceptances` | Текущие записи по user_id перезаписываются/удаляются, истории нет | Отделить generation-scoped projection от append-only evidence; никакого auto-inherit |
| PAYMENT | 6 таблиц из §3.1 | Платёжный bounded context и законное хранение нельзя смешивать с удалением product generation | Не добавлять generation_id механически; отдельно определить payment-to-generation reference и retention policy |
| OPERATIONAL | `payment_user_locks`, `subscription_cancel_confirmations`, `payment_recovery_confirmations`, `ai_request_reconciliation_confirmations` | Операторские подтверждения и техническая сериализация | Разделить usage budget projection от durable operator audit; утвердить lifecycle до миграции |

**Счёт по source-level классификации после сверки:** PRODUCT 12 (10 commercial + 2 core), CONSENT_EVIDENCE 3, PAYMENT 6, OPERATIONAL 4 — всего 25. Таблицы `ai_usage` и `ai_requests` относятся к PRODUCT; `payment_user_locks`, `subscription_cancel_confirmations`, `payment_recovery_confirmations` и `ai_request_reconciliation_confirmations` — OPERATIONAL. Этот счёт описывает текущую классификацию в данном документе и не является разрешением на backfill.

## 7. Что нельзя выводить из исходников

1. Нельзя утверждать, что live SQLite и PostgreSQL имеют именно эти столбцы, типы, индексы и nullable/default.
2. Нельзя считать SQLite `BIGINT` эквивалентом live PostgreSQL BIGINT без каталожной проверки; SQLite хранит declared type и применяет affinity.
3. Нельзя считать, что все legacy базы уже прошли additive migrations.
4. Нельзя считать логические связи полноценными FK.
5. Нельзя считать timestamps или expiry columns доказательством реально выполняемого cleanup.
6. Нельзя присваивать generation по timestamp, текущему consent, payment/subscription или одному `user_id`.
7. Нельзя добавлять generation_id без изменения всех запросов, уникальности, ключей, worker send fences и account deletion/restore paths.

## 8. Следующие действия и ограничения

1. Выполнить повторный static inventory всех SQL statements и CRUD callsites, затем сверить этот документ с manifest.
2. Исправить несоответствия классификационных счётчиков (не менять факты DDL ради сохранения старого счёта).
3. Отдельно специфицировать key transition для каждой таблицы: PK/unique/index, owner, child references, delete semantics.
4. Только после 01.01.2027 и отдельного разрешения — runtime tests на synthetic fixtures. Подключение к конкретной реальной тестовой БД требует отдельного разрешения.
5. DDL/backfill запрещены без отдельного согласования.

Статус: source-level DDL map подготовлена; runtime tests не запускались; GitHub Actions не запускались; live DB не подключались; production, Infrlo, Neon и secrets не затрагивались.
