# Аудит CRUD callsites и generation fence

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Тип проверки: статическое чтение исходников, без подключения к БД и без исполнения кода.

## 1. Источники и зафиксированные версии

| Файл | Blob SHA | Назначение |
|---|---|---|
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | профиль и незавершённая диагностика |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | продуктовые, consent, payment и operational таблицы |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | команды диагностики, приватности, удаления |
| `commercial.py` | `09f496b1bf98b6ab05451ef1773a2513f8d98253` | платные сценарии, AI и worker |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | инициализация и запуск worker |

SHA — идентификаторы прочитанных blob на указанной ветке. Если исходники изменятся, аудит callsites нужно повторить.

## 2. Главный вывод

В текущем runtime-контракте функции хранения принимают `user_id` (или только `request_id` / `task_id`) и не принимают ожидаемый `generation_id`. Поэтому приложение пока не может доказать, что операция относится именно к тому поколению данных, в котором пользователь начал сценарий.

**Это не означает, что сейчас происходит межпользовательская утечка:** большинство пользовательских запросов уже ограничены Telegram `user_id`. Риск появляется при введении нескольких последовательных поколений одного и того же пользователя, при отзыве согласия/удалении во время незавершённой операции, при восстановлении из backup и при повторном использовании старых worker/FSM задач.

## 3. Базовое хранилище — все CRUD entrypoints

### `storage.py`

| Функция | Таблицы | Текущая область | Требуемый fence |
|---|---|---|---|
| `get_user(user_id)` | `user_answers` | `WHERE user_id` | `UserDataContext` + active generation |
| `_save_user_record(conn, answers)` | `user_answers` | UPSERT по PK `user_id` | передавать generation context; заменить PK/upsert conflict target |
| `save_user(answers)`, `complete_diagnostic(answers)` | `user_answers`, `diagnostic_progress` | по `user_id` | одна транзакция с тем же expected generation |
| `save_progress(answers,...)`, `get_progress(user_id)`, `delete_progress(user_id)` | `diagnostic_progress` | PK и фильтр `user_id` | generation-aware progress key; stale FSM не должен перезаписать новое поколение |
| `delete_user(user_id)` | `user_answers`, `diagnostic_progress` | удаляет только эти 2 таблицы | legacy-only; не использовать как полное удаление и не допускать обхода generation close |

**Ключевая миграционная проблема:** обе таблицы используют `user_id` как PK. Добавление nullable/NOT NULL `generation_id` без изменения PK и UPSERT не позволит хранить более одной генерации.

### Handler entrypoints в `bot.py`

- `start_diag` проверяет согласие, затем восстанавливает/создаёт прогресс через `get_progress` / `persist_progress`; контекст поколения не фиксируется в FSM.
- `persist_progress` сохраняет `UserAnswers` только по `user_id`.
- Шаги диагностики передают объект ответов через `save_user` / `complete_diagnostic`; expected generation не передаётся.
- `cmd_last_result` читает профиль через `get_user` и задачи через `list_tasks`.
- `cmd_financial_history` читает snapshots по `user_id`.
- `cmd_revoke_privacy` / `confirm_privacy_revoke` вызывают удаление продуктовых данных после явного подтверждения.
- `cmd_delete_me` / `confirm_delete_me` отключают recurring payment через Telegram и затем вызывают `delete_account_data`.

## 4. PRODUCT — коммерческое хранилище

### Диагностика, snapshots и планы

| Функции `commercial_storage.py` | Таблицы | Текущий ключ/фильтр | Fence |
|---|---|---|---|
| `finalize_diagnostic` | `user_answers`, `diagnostic_progress`, `financial_snapshots`, `action_tasks`, `task_reminders`, `action_plan_revisions`, `plan_diagnostic_links` | транзакция, в основном `user_id`; PK child records — UUID | один immutable context на всю транзакцию; все read/write/delete и связи scoped generation |
| `record_financial_snapshot`, `get_financial_snapshots` | `financial_snapshots` | `user_id` | snapshot owner + generation |
| `add_plan_tasks`, `list_tasks`, `complete_task` | `action_tasks`, `task_reminders` | `user_id`, task id | task и reminder должны иметь одинаковый generation |
| `_rebalance_overdue_tasks_in_transaction`, `rebalance_overdue_tasks` | `action_tasks`, `task_reminders`, `task_schedule_events` | `user_id`, task id | worker/transaction context; нельзя перенести задачу из закрытого поколения |
| `reschedule_task`, `carry_forward_archived_task` | `action_tasks`, `task_reminders`, `task_schedule_events` | `user_id`, task id, plan id | source и target task generation должны совпадать; carry-forward создаёт child только в active generation |
| `get_task_schedule_history`, `get_repeatedly_rescheduled_tasks`, `get_plan_adherence`, `task_progress`, `get_plan_calendar`, `get_plan_history`, `get_archived_open_tasks` | задачи, revisions, links, schedule events | `user_id` и связанные UUID | каждый join и подзапрос должен иметь generation predicate, а не только совпадение user/task id |

### Напоминания

- `get_reminder_settings`, `set_reminder_interval_hours`, `set_reminder_timezone`, `set_reminder_daily_time`, `set_reminders`, `advance_reminder` — `user_reminders` keyed by `user_id`.
- `get_due_reminders` возвращает только `user_id`; generation теряется уже в очереди.
- `get_due_task_reminders` возвращает task/user/title/due date, но не generation.
- `is_reminder_due` и `is_task_reminder_due` повторно проверяют время/consent-independent settings, но не generation.
- `advance_reminder` и `advance_task_reminder` обновляют по `user_id` или `user_id + task_id`.

**Обязательное изменение:** due-item должен нести `generation_id`; перед Telegram send worker повторно проверяет тот же generation и его active status. Повторный lookup текущего поколения вместо сохранённого expected generation запрещён: это создаёт TOCTOU, когда старое событие может быть отправлено от имени нового поколения. Daily reminder особенно чувствителен: в очереди сейчас только user_id, и новая подписка/согласие того же Telegram-пользователя может удовлетворить проверки для старого due item.

### AI usage и AI requests

Функции: `begin_ai_request`, `_finish_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id`, `reserve_ai_request`, `settle_ai_request`, `consume_ai_quota`, `record_ai_cost`, `list_pending_ai_requests`, `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation`, `reconcile_ai_request`.

- `ai_usage` имеет составной PK `(user_id, period)`; пользовательский лимит и персональный учёт затрат требуют generation scope.
- `ai_requests` keyed by `request_id`; в текущем DDL нет generation. Завершение запроса находит user/period через request_id, поэтому stale provider response может завершить запрос уже после закрытия поколения.
- `ai_request_reconciliation_confirmations` — операторская запись по request_id; перед изменением нужно отдельно определить, что должно сохраняться для финансового аудита.
- `can_spend_ai_budget` и global monthly totals суммируют все строки периода. Глобальный лимит расходов сервиса нельзя обнулять при закрытии пользовательского поколения. Персональный quota projection и глобальный immutable spend ledger нужно разделить, а не механически добавить generation_id ко всем суммам.

**Обязательное изменение:** контекст фиксируется до чтения профиля/consent и создания резерва; тот же context сохраняется в ai_requests; fence проверяется до отправки внешнему провайдеру, после ответа провайдера, до settlement и непосредственно перед отправкой ответа пользователю. Закрытое поколение не должно получать ответ или менять свои продуктовые лимиты. Провайдерский вызов нельзя отменить атомарно с DB — этот внешний side effect требует отдельной saga/reconciliation.

### Expenses

- `save_expense_breakdown`, `get_expense_breakdown`, `delete_expense_breakdown`, `cleanup_expired_expense_breakdowns` работают с `expense_breakdowns`.
- PK `user_id`; CRUD по `user_id`; cleanup глобальный по expiry.
- Персональные операции должны принимать context. Глобальная cleanup может оставаться глобальной, но удалять только истёкшие записи и учитывать generation retention policy.

## 5. CONSENT_EVIDENCE

- `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent` — `ai_consents`.
- `accept_privacy_consent`, `has_privacy_consent`, `revoke_privacy_consent` — `privacy_acceptances`.
- `accept_terms`, `has_accepted_terms` — `terms_acceptances`.

Текущие consent таблицы keyed by `user_id`, grant обновляет одну строку, revoke удаляет её. Это не append-only доказательная история. Нужны:
1. отдельная история grant/revoke/version/time/source;
2. generation-scoped действующая проекция;
3. явное новое согласие для нового generation;
4. отдельное согласие на AI для конкретного поколения;
5. отказ по умолчанию, если generation/consent evidence недоступны.

Не использовать факт подписки или `/start` как основание нового согласия.

## 6. PAYMENT и OPERATIONAL — не применять product fence автоматически

### Payment functions

`create_payment_intent`, `mark_payment_intent_failed`, `get_payment_intent`, `claim_payment_intent_for_checkout`, `activate_subscription`, `record_confirmed_payment_for_review`, payment-event/recovery/renewal/refund/chain-cancel functions, `get_subscription`, `mark_subscription_cancelled`, `sync_subscription_auto_renew`, `get_payment_by_charge_id`, `has_unresolved_payment_activity`, `record_orphan_star_payment_for_refund`, `reconcile_payment_event_as_processed`.

Таблицы payment/chain/subscription нельзя удалять вместе с product generation без утверждённой юридической/учётной политики. Нельзя автоматически привязывать старый entitlement к новому product generation. Для checkout потребуется явная запись, какое поколение инициировало оплату, но это не означает, что платежная запись удаляется при закрытии поколения.

**Обнаруженное поведение, требующее отдельного решения:** текущие `revoke_privacy_consent` и `delete_account_data` удаляют `payment_intents` и `payment_recovery_confirmations`, хотя остальные платежные журналы/подписки в основном сохраняются. Перед будущим рефакторингом нужно решить, какие незавершённые intents/recovery confirmations закрываются/аннулируются и какие доказательства сохраняются. Нельзя менять это без owner/legal policy.

### Operational tables

- `payment_user_locks` — техническая блокировка платёжного контекста; не удалять во время активной операции.
- `subscription_cancel_confirmations`, `payment_recovery_confirmations`, `ai_request_reconciliation_confirmations` — операторские подтверждения. Удаление/retention и связь с product generation должны быть определены отдельно.
- Операторские записи могут содержать admin/user/charge/request identifiers; не считать их автоматически обезличенными.

## 7. Cross-layer сценарии и риски

| Сценарий | Текущее поведение | Требуемая защита |
|---|---|---|
| Новая диагностика после revoke/delete | текущий профиль keyed by user_id; согласие создаётся заново по user_id | новый generation только после явного consent; старые rows не становятся активными |
| Старый FSM ответ после close | FSM хранит `UserAnswers` без generation id | generation id в FSM; каждый handler сравнивает с сохранённым context |
| Финализация диагностики | транзакция атомарна, но только в границах user_id | generation lock/fence внутри транзакции и проверка generation перед commit |
| Daily/task reminder уже попал в due list | worker перепроверяет consent/subscription/time, но не generation | due item хранит expected generation; active check перед send и advance |
| AI provider ответил после revoke/delete | reservation и request keyed by request_id; после await нет generation fence | до provider, после provider, перед settlement и перед send проверять исходный context |
| Account deletion / revoke | массовые DELETE по user_id | prepare/close generation; fence; удалить только закрытое поколение; внешний ledger saga и replay |
| Backup restore | restore может вернуть данные до удаления | независимый deletion ledger replay до старта handlers/workers |
| Payment while generation closes | отдельный payment lock и subscription chain | согласовать checkout/payment intent lifecycle; не смешивать product close и payment audit |

## 8. Приоритеты внедрения (без изменения текущего поведения в этом аудите)

1. **Foundation:** `UserDataContext`, generation repository, active/closed state, unique constraints, operation coordinator, external deletion ledger contract.
2. **Core profile:** `user_answers`, `diagnostic_progress`, FSM and diagnostic handlers.
3. **Product plans:** snapshots, tasks, revisions, task links, schedule history, carry-forward.
4. **Reminders:** generation-carrying due payload and pre-send fence.
5. **Consent lifecycle:** append-only evidence and per-generation current projection.
6. **Paid product/AI:** expenses, AI usage, requests, pre/post-provider fence, reconciliation.
7. **Payment boundary:** separate checkout origin-generation reference and close/recovery policy; preserve accounting evidence.
8. **Deletion/restore:** close saga, external ledger, tombstone replay before workers.
9. **SQLite/PostgreSQL parity:** migrations, unique keys, indexes, query semantics, transaction/locking review.

## 9. Неизменённые ограничения и статус

- Документ фиксирует source-level risks; он не утверждает, что инцидент уже произошёл.
- Код приложения не изменён.
- Никаких миграций, DDL, backfill, DB connections, runtime tests или GitHub Actions не запускалось.
- Production, Infrlo, Neon и секреты не затрагивались.
- PR #8 остаётся Draft/open/unmerged; merge workflow не изменялся.
- Перед реализацией требуется отдельный design review таблиц payment/operational и согласование generation close semantics.
