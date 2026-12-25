# G85 — Граф SQL-зависимостей таблиц и безопасный порядок разделения миграций

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Источники: `commercial_storage.py` SHA `b0a823cebfc5ed294a3828258175a1f857768c2e`; `storage.py` SHA `c09a051b452123071991cea517d53b124185d91b`. Статический анализ, без исполнения.

## 1. Исправление инвентаризации G84

Полная проверка initializer учитывает обычные и уникальные индексы:
- 7 обычных `CREATE INDEX IF NOT EXISTS`;
- 2 `CREATE UNIQUE INDEX IF NOT EXISTS`;
- всего 9 индексов;
- 15 ALTER-путей: 14 буквальных вызовов плюс динамический шаблон для `ai_usage`;
- 7 таблиц затронуты ALTER.

G84 исправлен коммитом `babee4213a3a6f5cf290390112b3f40a99e7bda9`; blob SHA `69ba0ff8decffa8ea3fc7fb17ec104751a9f67da`. Readback подтвердил оба partial unique indexes и исправленное число 9.

## 2. Метод и границы доказательства

- Проанализировано 102 top-level функции `commercial_storage.py`.
- Для функций сопоставлены упоминания 23 таблиц initializer и SQL-операторы.
- Проверен DDL initializer: явных `FOREIGN KEY` или `REFERENCES` не найдено.
- Это не доказывает отсутствие зависимостей: они выражены joins, subqueries, transaction ordering, business invariants и кодом приложения.
- Динамически собранные запросы и транзитивные вызовы требуют отдельного AST/dataflow review.

## 3. Внутридоменные зависимости

### PAY1 — платежный контекст

| Поток | Совместно участвующие таблицы | Зависимость |
|---|---|---|
| Создание/claim checkout | `payment_user_locks`, `payment_intents`, `subscriptions` | per-user serialization и запрет конфликтующего checkout |
| Активация платежа | `payment_intents`, `payments`, `telegram_subscription_chains`, `subscriptions`, иногда locks | транзакционная смена статуса, ledger и entitlement projection |
| Разбор confirmed payment | `payments`, `telegram_subscription_chains`, `confirmed_payment_reviews`, `payment_intents` | review не выдает доступ до reconciliation |
| Восстановление first/renewal payment | `payments`, `telegram_payment_events`, `confirmed_payment_reviews`, `payment_recovery_confirmations`, `telegram_subscription_chains`, `subscriptions`, intents/locks | проверка полного набора доказательств и точного charge chain |
| Отмена цепочки | `subscription_cancel_confirmations`, `telegram_subscription_chains`, `subscriptions` | внешний Telegram результат отделен от локальной синхронизации |
| Refund | `payments`, locks, chains, reviews/events, `subscriptions` | возврат старого платежа не снимает более позднее entitlement |
| Reconciliation event | `telegram_payment_events`, payments, chains, reviews, subscriptions | событие processed только после точного совпадения payment/entitlement/chain |

**Вывод PAY1:** перечисленные таблицы должны мигрировать как единый платежный bounded context или совместимый expand-first набор с общей версией контракта. Разносить payment intent, ledger, event inbox и subscription chain на независимые cutover нельзя без общей транзакционной/сверочной модели.

### P1 — продуктовые данные и планы

| Функция | Совместно затронутые таблицы | Риск |
|---|---|---|
| `finalize_diagnostic` | `financial_snapshots`, `action_tasks`, `action_plan_revisions`, `plan_diagnostic_links`, `task_reminders` | диагностика, новый план, связи и reminders согласуются одним flow |
| `add_plan_tasks` | `action_tasks`, `action_plan_revisions`, `task_reminders` | частичный план при раздельной миграции |
| `complete_task` | `action_tasks`, `task_reminders` | completion и reminder должны согласоваться |
| rebalance/reschedule | `action_tasks`, `task_schedule_events`, `task_reminders` | дата, audit event и reminder next_at должны совпадать |
| `get_plan_history` | `action_tasks`, `action_plan_revisions`, `plan_diagnostic_links` | read model объединяет revision/task/diagnostic data |
| `carry_forward_archived_task` | `action_tasks`, `task_reminders` | перенос задачи сохраняет корректное расписание |

**Вывод P1:** snapshots/plans/tasks/revisions/diagnostic links требуют согласованного expand/compatibility периода. Нельзя cutover одной таблицы, если handlers продолжают multi-table transactions через старое API.

### P2 — напоминания

| Функция | Таблицы | Риск |
|---|---|---|
| `set_reminder_interval_hours` | `user_reminders`, `action_tasks`, `task_reminders` | интервал влияет на расписание задач |
| `get_due_task_reminders` / `is_task_reminder_due` | `task_reminders`, `action_tasks`, `user_reminders` | eligibility определяется тремя таблицами |
| `advance_task_reminder` | те же три таблицы | продвижение очереди требует повторной проверки |
| diagnostic/plan/task writers | P1 + `task_reminders` | P1 напрямую изменяет reminder data |

**Вывод P2:** reminder schema/queue нельзя отделить от P1 writer compatibility. Безопасный порядок: совместимые структуры и адаптеры → миграция P1 writers → P2 lease/delivery. Нельзя запускать новый worker, пока старые writers обходят generation/lease semantics.

### AI1 — AI запросы и учет

| Функция | Таблицы | Зависимость |
|---|---|---|
| `begin_ai_request` / `_finish_ai_request` | `ai_requests`, `ai_usage` | request lifecycle и per-user quota/accounting согласованы |
| reserve/settle/quota APIs | `ai_usage` | legacy и modern API используют одну таблицу |
| `reconcile_ai_request` | `ai_requests`, `ai_usage`, `ai_request_reconciliation_confirmations` | request и usage меняются согласованно |
| `get_operational_queue_summary` | AI + PAY1 таблицы | общая admin read-model, не единая ownership |

**Вывод AI1:** `ai_usage` нельзя мигрировать как простую quota table, пока она также источник глобальной суммы расходов. Сначала разделить user quota и global provider accounting. Сохранить operation identity при миграции request/reconciliation.

## 4. Межконтекстные зависимости, блокирующие наивное разделение

| Функция | Контексты | Фактическое пересечение | Требуемое решение |
|---|---|---|---|
| `revoke_privacy_consent` | C1 + P1 + P2 + AI1 + часть PAY1 | удаляет consent, product data, AI request/usage и некоторые payment intent/recovery rows | lifecycle coordinator, durable journal, mutex, deletion ledger, typed cleanup, postconditions |
| `delete_account_data` | OPS1 + P1 + P2 + AI1 + C1 + payment boundary | удаляет product/consent/AI и часть незавершенных payment records; меняет subscription projection; сохраняет подтвержденную платежную историю | отделить payment evidence retention от пользовательских данных; owner-approved scope; bounded saga |
| `get_operational_queue_summary` | PAY1 + AI1 | общая агрегированная admin read-only выборка | orchestration/read model, независимые репозитории |
| `get_payment_by_charge_id` | PAY1 | payment + subscription projection | версионированный entitlement projection contract |
| `finalize_diagnostic` | P1 + P2 | продуктовая финализация меняет task reminders | единая транзакция либо receipt/outbox protocol |
| `set_reminder_interval_hours` | P2 + P1 | массово читает/обновляет tasks и reminder queue | явная generation-scoped команда и queue invalidation |

**Критический вывод:** перенос функций в отдельные модули не устраняет транзакционные зависимости. Особенно опасно вынести revoke/delete в отдельные репозитории, сохранив старые прямые DELETE loops.

## 5. Логические связи без физических FK

В DDL initializer не найдено явных FK/REFERENCES. Однако код использует следующие logical references:
- `task_schedule_events.task_id` → `action_tasks.task_id`;
- `task_reminders.task_id` → `action_tasks.task_id`;
- `action_plan_revisions.previous_plan_id` → `action_plan_revisions.plan_id` (частичная уникальность previous_plan_id поддерживает lineage);
- `plan_diagnostic_links.plan_id` → `action_plan_revisions.plan_id`;
- `plan_diagnostic_links.snapshot_id` → `financial_snapshots.snapshot_id`;
- payment intent payload / payment payload / chain invoice payload образуют checkout/payment business relation;
- `subscriptions.last_payment_charge_id` и `telegram_charge_id` ссылаются на payment evidence по бизнес-правилу;
- `ai_request_reconciliation_confirmations.request_id` → `ai_requests.request_id`;
- `ai_usage(user_id,period)` агрегирует quota/spend и не имеет стабильного operation-level FK.

Эти связи нужно фиксировать в migration manifests как logical ownership/reference constraints. Отсутствие физического FK не позволяет переносить таблицы независимо.

## 6. Безопасная последовательность миграций

1. **S0 — schema baseline/readiness:** зафиксировать SQLite/PG schema в разрешенной изолированной среде; startup перестает выполнять DDL/DML.
2. **OPS1-F + C1 — lifecycle/consent foundation:** durable user mutex, generation state/context, lifecycle journal, consent evidence и deletion ledger receipt.
3. **PAY1 — платежный контекст:** может идти параллельно OPS1-F после S0, но checkout/payment/refund/chain сохраняют целостность и не получают generation_id по умолчанию.
4. **P1 — продуктовые данные:** совместимым набором мигрировать snapshots, plans, tasks, revisions, links и expense reports; сохранить совместимость writers/readers.
5. **P2 — reminders:** после P1 writer compatibility и OPS1-F; затем generation-bound queue occurrence, lease/fencing, delivery authorization и reconciliation.
6. **AI1 — AI lifecycle/accounting:** после C1/OPS1-F и G42/G44; разделить global accounting, мигрировать requests/reconciliation, сохранить operation_id и final delivery fence.
7. **OPS1-C — close saga:** после adapters всех контекстов: bounded cleanup, tombstone/restore replay, operator review, final postconditions.

Порядок — анализ зависимостей, не разрешение на DDL/production и не замена D-01–D-10/G34 approval.

## 7. Минимальный cutover checklist

- Старые и новые writers не создают противоречивые записи во время compatibility window.
- Все readers переведены либо защищены временным adapter.
- PK/unique/index semantics и partial indexes сохранены.
- Transaction boundary не пересекает независимые UoW без coordinator/outbox.
- Logical references и row counts проверяются preflight/postflight.
- Retry после неизвестного commit не создает duplicate и не теряет intent.
- Rollback не восстанавливает удаленные данные или отозванное согласие.
- Deletion ledger/tombstone replay выполняется после backup restore до старта workers.
- Для Telegram/AI сохраняется UNKNOWN/reconciliation; blind retry запрещен.
- SQLite/PostgreSQL contract tests подтверждают одинаковые инварианты.

## 8. Не выполнялось

Не выполнялись Python/AST runtime, компиляция, тесты, GitHub Actions, SQL, SQLite/Neon подключения, DDL/DML, миграции, deployment/restart, Telegram/provider calls, изменения Infrlo/production/secrets или PR merge/workflow. Изменялся только документ в рабочей ветке.

## 9. Статус

**NO-GO.** Выявлены межконтекстные transaction edges. G34 и D-01–D-10 открыты; concrete adapters, lifecycle fence, deletion ledger, global AI accounting split, тестовые и release evidence отсутствуют/не подтверждены.
