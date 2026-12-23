# G84 — Точная инвентаризация init_commercial_db и сверка миграционного backlog

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Источник: `commercial_storage.py`, blob SHA `b0a823cebfc5ed294a3828258175a1f857768c2e`, функция `init_commercial_db`, строки 32–344. Только статический анализ.

## 1. Результат точного извлечения

| Операция внутри initializer | Количество |
|---|---:|
| `CREATE TABLE IF NOT EXISTS` | 23 |
| `CREATE INDEX IF NOT EXISTS` | 7 |
| `CREATE UNIQUE INDEX IF NOT EXISTS` | 2 |
| Всего уникальных имен индексов в initializer | 9 |
| Буквальные `ALTER TABLE` | 14 |
| Дополнительный динамический `ALTER TABLE ai_usage` | 1 |
| Итого ALTER-операций по исходному коду | 15 |
| Различных таблиц, затронутых ALTER | 7 |
| `PRAGMA table_info` introspection | 7 |
| Backfill `INSERT INTO task_reminders … SELECT` | 1 |
| Backfill `UPDATE action_tasks` | 1 |
| Backfill `UPDATE subscriptions` | 1 |
| Явный `conn.commit()` | 1 |

**Уточнение относительно G75:** прежняя сводка указывала 14 ALTER по 6 таблицам и 9 индексов. Повторная проверка подтверждает 15 ALTER по 7 таблицам и 9 индексов: 7 обычных CREATE INDEX и 2 CREATE UNIQUE INDEX (один из них находится в условно выполняемой миграционной части). Значение 9 индексов подтверждается, прежний подсчет G84 был неполным. Это исправление инвентаризации, а не изменение кода.

## 2. Полный список создаваемых таблиц и bounded context

| Таблица | Контекст | Комментарий |
|---|---|---|
| `payment_intents` | PAY1 | checkout intent |
| `payment_user_locks` | PAY1 | платежная блокировка, не lifecycle mutex |
| `payments` | PAY1 | платежный ledger |
| `telegram_subscription_chains` | PAY1 | цепочки Stars-подписок |
| `subscription_cancel_confirmations` | PAY1 | подтверждение отмены цепочки |
| `confirmed_payment_reviews` | PAY1 | разбор подтвержденных платежей |
| `telegram_payment_events` | PAY1 | durable payment inbox |
| `payment_recovery_confirmations` | PAY1 | подтверждение восстановления платежа |
| `subscriptions` | PAY1 projection | entitlement/subscription projection; ownership и межконтекстный контракт требуют явного утверждения |
| `financial_snapshots` | P1 | финансовые снимки диагностики |
| `action_tasks` | P1 | задачи плана |
| `task_schedule_events` | P1 | история изменения расписания |
| `action_plan_revisions` | P1 | версии плана |
| `plan_diagnostic_links` | P1 / review | связь плана и диагностики, классификация ранее provisional |
| `user_reminders` | P2 | настройки и расписание напоминаний |
| `task_reminders` | P2 | напоминания по задачам |
| `ai_consents` | AI1 / C1 review | текущая проекция AI-согласия, не append-only evidence |
| `privacy_acceptances` | C1 | текущая проекция согласия на обработку |
| `terms_acceptances` | C1 | принятие условий |
| `ai_usage` | AI1 / MIXED review | quota и provider spend сейчас смешаны |
| `expense_breakdowns` | P1 | сохраненный отчет расходов с TTL |
| `ai_request_reconciliation_confirmations` | AI1 | подтверждение админской сверки AI |
| `ai_requests` | AI1 | журнал AI-запросов |

Табличная классификация не является утверждением владельца: все решения G25/D-01–D-10 сохраняют прежний статус до явного согласования.

## 3. Девять индексов

1. `idx_subscription_chains_user_state` → `telegram_subscription_chains(user_id,state)` — PAY1.
2. `idx_subscription_chains_user_payload` → `telegram_subscription_chains(user_id,invoice_payload)` — PAY1.
3. `idx_subscription_chains_last_charge` → `telegram_subscription_chains(last_charge_id)` — PAY1.
4. `idx_telegram_payment_events_status_received` → `telegram_payment_events(status,received_at)` — PAY1.
5. `idx_task_schedule_events_user_task` → `task_schedule_events(user_id,task_id,created_at)` — P1.
6. `idx_plan_diagnostic_links_user` → `plan_diagnostic_links(user_id,created_at)` — P1/review.
7. `idx_task_reminders_due` → `task_reminders(enabled,next_at)` — P2.
8. `idx_action_plan_revisions_previous` → `action_plan_revisions(previous_plan_id)` с частичным условием `previous_plan_id IS NOT NULL` — P1.
9. `idx_action_tasks_supersedes` → `action_tasks(supersedes_task_id)` с частичным условием `supersedes_task_id IS NOT NULL` — P1.

## 4. ALTER-миграции: точные таблицы и изменения

| Таблица | Изменения |
|---|---|
| `action_tasks` | `schedule_locked`, `plan_id`, `supersedes_task_id` |
| `user_reminders` | `interval_hours`, `timezone_name`, `daily_time` |
| `payment_recovery_confirmations` | `user_id`, `auto_renew` |
| `payment_intents` | `checkout_claimed_at`, `checkout_query_id` |
| `subscriptions` | `auto_renew`, `last_payment_charge_id` |
| `payments` | `status` |
| `ai_usage` | динамический цикл добавляет набор колонок; точные имена и типы формируются из локального списка в initializer |

Всего 14 статически видимых ALTER statements плюс один ALTER в цикле по колонкам `ai_usage`. Важно не смешивать число SQL-вызовов и число новых колонок: динамический цикл может добавить несколько колонок за один и тот же шаблонный вызов.

## 5. Backfill и неоднозначность данных

### 5.1 task_reminders

Initializer переносит/создаёт записи напоминаний через `INSERT INTO task_reminders … SELECT`. Это DML при старте. Перед выделением P2 migration необходимо определить:
- критерий идемпотентности и уникальность task_id;
- поведение при частично созданных reminder rows;
- сохранение выключенных/просроченных состояний;
- проверку числа исходных и целевых строк;
- migration receipt и rollback/recovery path.

### 5.2 action_tasks.plan_id

Backfill формирует legacy plan identity из `user_id` и `created_at`. Это синтетическая группировка, а не доказанная историческая связь с исходным планом. Нельзя автоматически считать полученную связь достоверной. Требуется явная маркировка legacy/quarantined или отдельное owner-approved правило.

### 5.3 subscriptions.last_payment_charge_id

Backfill выбирает payment evidence на основе временного порядка. Timestamp не всегда достаточен для доказательства корректной цепочки платежей при совпадениях, неполной истории или повторных событиях. Неоднозначные случаи должны попасть в review/quarantine, не в автоматическую привязку.

## 6. PR-ready migration split

| Migration unit | Содержимое | Зависимости / условия |
|---|---|---|
| C1 | privacy/terms/AI consent schema и evidence lifecycle | owner decision; append-only evidence policy |
| P1 | financial snapshots, plans, tasks, revisions, diagnostic links, expense reports | OPS1-F и generation-aware ownership; diagnostic receipt |
| P2 | reminder settings/task queue | P1 + OPS1-F; durable lease/delivery authorization |
| PAY1 | payment intents, payment locks, payments, chains, inbox/review/recovery/subscription projection | отдельный payment transaction contract; не generation-scoped по умолчанию |
| AI1 | AI requests, per-user quota, reconciliation, consent projection | C1 + OPS1-F + G42/G44; разделить global accounting |
| OPS1-F | lifecycle mutex, generation state, operation journal, deletion ledger/tombstone | до product/AI cutover |
| OPS1-C | close saga, bounded cleanup, replay, postconditions | после адаптеров всех контекстов |
| S0 | connection factories, schema baseline, read-only readiness | до всех миграций |

Нельзя переносить `init_commercial_db` как единую «миграцию коммерческой схемы»: таблицы принадлежат разным контекстам и имеют разные требования к retention, consent, ownership, idempotency и rollback.

## 7. Обязательные статические и runtime gates перед миграцией

- Зафиксировать точный source SHA и schema baseline для SQLite и PostgreSQL.
- Для каждой таблицы утвердить owner/context, PK/FK/UNIQUE, nullability, retention, deletion behavior.
- Отделить read-only readiness от миграционного runner.
- У каждой migration unit — version, checksum, applied receipt, preflight, bounded transaction, postconditions и rollback/recovery instructions.
- Backfill с неоднозначной связью не выполнять автоматически.
- Проверить SQLite/PostgreSQL parity, включая типы, PK nullability, ON CONFLICT, rowcount и transaction semantics.
- Выполнять только в отдельно разрешенной изолированной среде; текущие запреты на тесты/Actions/DB/production остаются в силе.

## 8. Что не выполнялось

Не запускались Python, тесты, компиляция, GitHub Actions, SQL, SQLite или Neon. Не менялись app code, схема, production, Infrlo, Telegram, провайдеры, секреты, PR и merge workflow. Документ является статическим аудитом исходника.

## 9. Статус

**NO-GO.** Этот аудит уточняет объем initializer, но не закрывает G34, D-01–D-10, migration approval, конкретные adapters, generation fences, accounting separation, test evidence или release gate.
