# Дополнение: SQL/JOIN и массовые операции в generation fence audit

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический поиск SQL-шаблонов; никаких запросов к БД и runtime операций.

## 1. Цель проверки

Дополнительно к CRUD-таблице проверены SQL-шаблоны в storage.py и commercial_storage.py: динамически собранные запросы, JOIN, EXISTS, подзапросы, массовые DELETE/UPDATE, UPSERT и системная очистка. Это закрывает часть ранее отмеченного пробела по query-level ownership, но не является доказательством полного call-graph coverage.

Исходные SHA:
- storage.py: c09a051b452123071991cea517d53b124185d91b
- commercial_storage.py: b0a823cebfc5ed294a3828258175a1f857768c2e

## 2. Обнаруженные SQL-паттерны, которые требуют generation-aware изменения

### 2.1. Core storage

- get_user: SELECT по user_id.
- _save_user_record: INSERT/UPSERT с ON CONFLICT(user_id).
- save_progress: INSERT/UPSERT с ON CONFLICT(user_id).
- get_progress и delete_progress: SELECT/DELETE по user_id.
- complete_diagnostic: удаление progress по user_id.
- delete_user: массовое удаление двух core-таблиц по user_id.

Критическое ограничение остаётся прежним: ключи user_id сейчас не допускают параллельные поколения. Замена только WHERE без пересмотра PK/UNIQUE/ON CONFLICT недостаточна.

### 2.2. finalize_diagnostic — атомарная группа

Внутри одной транзакции обнаружены:
- SELECT существующего diagnostic_progress;
- SELECT profile/answers и существующего snapshot;
- DELETE progress;
- INSERT financial_snapshots;
- ограничение истории snapshots через DELETE ... NOT IN (SELECT ...);
- чтение агрегатов существующего плана;
- UPDATE action_tasks для архивации/сохранения выполненных задач;
- UPDATE task_reminders для отключения прежних напоминаний;
- INSERT action_tasks, task_reminders, action_plan_revisions и plan_diagnostic_links.

При реализации один ctx должен быть проверен в начале транзакции и использоваться во всех этих запросах. Ограничение snapshot history и архивация задач должны фильтровать generation, а не только user_id. Все созданные дочерние строки должны получить тот же generation_id. Нельзя смешивать задачи/снимки из двух поколений в агрегатах плана.

### 2.3. Планы, задачи и история

Обнаружены JOIN/EXISTS и несколько связанных запросов:
- get_repeatedly_rescheduled_tasks: action_tasks JOIN task_schedule_events;
- get_plan_history: action_tasks LEFT JOIN action_plan_revisions и LEFT JOIN plan_diagnostic_links;
- get_archived_open_tasks: NOT EXISTS/anti-join для проверки уже перенесённой задачи;
- carry_forward_archived_task: отдельные SELECT источника, текущего плана и проверки duplicate, затем INSERT новой задачи/reminder;
- complete_task и reschedule_task: несколько UPDATE/INSERT между action_tasks, task_reminders и task_schedule_events;
- _rebalance_overdue_tasks_in_transaction: SELECT overdue tasks, затем UPDATE задач/reminders и INSERT schedule events.

Требования:
1. У каждого JOIN обе стороны должны иметь совместимую generation принадлежность.
2. EXISTS/NOT EXISTS должен коррелировать не только по task_id/user_id, но и по generation или проверенному parent ownership.
3. carry-forward не может копировать данные в новое поколение автоматически; нужна отдельная разрешённая политика и явное создание новой задачи.
4. Автоматический rebalance не должен перемещать задачу между поколениями или менять закрытое поколение.
5. Все UPDATE должны проверять rowcount и точное владение сущностью.

### 2.4. Напоминания — точные query gaps

- get_due_reminders сейчас выбирает только user_id из user_reminders.
- get_due_task_reminders соединяет task_reminders с action_tasks по task_id + user_id и с user_reminders по user_id.
- is_task_reminder_due повторяет эти JOIN.
- advance_task_reminder обновляет reminder и проверяет существование task через EXISTS по task_id/user_id.
- set_reminder_interval_hours пересчитывает due для task reminders через JOIN task_reminders/action_tasks.
- settings UPSERT использует ON CONFLICT(user_id).

Все эти ключи и результаты должны стать generation-bound. В частности, очередь не может терять generation_id; иначе старый due item после повторного согласия потенциально пройдёт проверки нового состояния пользователя.

### 2.5. AI и квоты

Обнаружены следующие query families:
- ai_usage: SELECT/UPSERT по (user_id, period);
- глобальный spend: SUM(cost_kopecks) по period;
- ai_requests: INSERT и SELECT/UPDATE по request_id;
- settlement: SELECT request row FOR UPDATE, затем UPDATE ai_usage и ai_requests;
- reconciliation: SELECT confirmation/request FOR UPDATE, SELECT ai_usage FOR UPDATE, затем UPDATE usage/request/confirmation;
- pending queue: SELECT request_id/user_id/period/reserve;
- advisory lock в PostgreSQL keyed from user identity.

Нужно различать:
- generation-scoped персональную квоту/usage;
- глобальный cumulative spend сервиса;
- immutable request record, который сохраняет исходный generation;
- operator reconciliation evidence, которое имеет собственную retention policy.

Нельзя заменить ключ квоты на generation_id и тем самым сбросить/обнулить глобальный spend. Нельзя завершать request по request_id без проверки исходного generation binding. Reconciliation старого запроса не должна менять квоту нового поколения.

### 2.6. Consent, expenses и bulk cleanup

- ai_consents и privacy_acceptances: UPSERT/SELECT/DELETE по user_id.
- terms_acceptances: UPSERT по user_id, проверка user_id + version.
- expense_breakdowns: UPSERT/SELECT/DELETE по user_id; чтение может сначала удалить истёкшую запись.
- cleanup_expired_expense_breakdowns: глобальный DELETE по expires_at.
- revoke_privacy_consent и delete_account_data: удаляют связанные AI reconciliation confirmations через subquery по ai_requests, затем проходят по динамическому списку таблиц и выполняют DELETE по user_id; дополнительно account deletion обновляет subscription.

Динамические таблицы в bulk delete требуют отдельной allowlist-проверки. Для каждой таблицы необходимо явно классифицировать: product generation, consent evidence, payment evidence или operational evidence. Нельзя автоматически включать таблицу в общий DELETE только потому, что в ней есть user_id. В частности, payment_intents и payment_recovery_confirmations требуют отдельной согласованной политики; существующее поведение не следует менять в рамках технического fence без owner/legal decision.

Глобальный TTL cleanup не должен удалять строки по одному лишь user_id, но должен сохранять lineage и применять утверждённые retention правила. До введения generation_id нельзя считать cleanup generation-safe автоматически.

## 3. Схемные и миграционные SQL-паттерны вне обычного CRUD

- init_db и init_commercial_db создают таблицы и индексы, проверяют схему и выполняют additive/legacy migrations.
- SQLite money migration использует SELECT * и перенос строк во временную таблицу с заменой исходной таблицы.
- PostgreSQL money migration анализирует information_schema и выполняет UPDATE NULL значений.
- commercial init выполняет backfill task_reminders из открытых action_tasks, обновления legacy plan_id и subscription last charge из payment journal.

Эти операции не должны запускать generation lifecycle. Перед generation migration нужен отдельный migration version/state, backup, read-only schema profile, explicit legacy mapping и проверка количества/ключей. Legacy backfill нельзя выполнять как неявный побочный эффект обычного startup.

## 4. Приоритетные query-level acceptance tests

1. Один user_id с двумя generation_id: все SELECT возвращают только ожидаемое поколение.
2. Все UPSERT конфликтуют в рамках поколения и не перезаписывают соседнее поколение.
3. JOIN, LEFT JOIN, EXISTS и NOT EXISTS не связывают строки разных поколений.
4. Snapshot retention удаляет только старые snapshots того же поколения.
5. Плановая архивация и rebalance не меняют закрытое/соседнее поколение.
6. Carry-forward не переносит запись без разрешённой политики и явного действия.
7. Due reminder envelope содержит generation и stale item не может быть отправлен/продвинут.
8. AI settlement/reconciliation старого request не меняет usage нового поколения.
9. Bulk delete использует явный allowlist и не затрагивает payment/operational records без policy.
10. TTL cleanup удаляет только подходящие expired rows и не разрушает lineage.
11. SQLite и PostgreSQL возвращают одинаковую логическую область строк для всех перечисленных запросов.
12. Миграция/backfill идемпотентны, имеют dry-run/verification и не стартуют автоматически при неполном состоянии.

## 5. Остаточные ограничения

- Проверены текстовые SQL-паттерны в двух storage-файлах на зафиксированных SHA.
- Не доказана полнота динамического построения SQL во всех Python-модулях.
- Не проверены реальные схемы production SQLite и Neon PostgreSQL.
- Не выполнены EXPLAIN, live schema profile, migration rehearsal, runtime tests или concurrency tests.
- Никакой код, DDL, данные, production, Infrlo, Neon или секреты не изменялись.
- Перед реализацией требуется отдельный повторный scan после любых source changes и согласование payment/operational retention policy.
