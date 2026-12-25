# G10 — function-to-table и context-fence inventory

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: статический source inventory; runtime/tests/Actions/DB не запускались.

## 1. Источники и охват

| Файл | Blob SHA | Строк | Объявлений функций |
|---|---|---:|---:|
| storage.py | c09a051b452123071991cea517d53b124185d91b | 535 | 17 |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e | 4073 | 102 |

Перечислены все 119 объявления def в двух storage-модулях, включая приватные helpers. Это полнота declaration-level для этих двух файлов, но не полный call graph репозитория.

Также просмотрены bot.py (1128 строк), commercial.py (3875), main.py (84), diagnostic.py (363), а также G6–G9. Таблицы извлечены статическим поиском SQL-операторов внутри тела функций; динамический SQL, helper indirection и неявные FK effects требуют отдельной проверки.

## 2. Полный inventory storage.py

Все функции профиля/диагностики относятся к PRODUCT; connection, schema и migration helpers — OPERATIONAL.

| Строка | Функция | SQL tables | Класс | Context/fence
|---:|---|---|---|---|
| 34 | _backend | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 42 | _migration_allowed | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 46 | _validate_progress_payload | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 95 | _execute | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 103 | get_db | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 137 | _sqlite_create_user_table | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 155 | _migrate_sqlite_money_schema | has, user_answers, user_answers_v2 | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 263 | _migrate_postgres_money_schema | user_answers | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 332 | init_db | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 375 | get_user | user_answers | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 398 | _save_user_record | user_answers | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 433 | save_user | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 439 | complete_diagnostic | diagnostic_progress | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 451 | save_progress | diagnostic_progress | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 477 | get_progress | diagnostic_progress | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 511 | delete_progress | diagnostic_progress | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 521 | delete_user | diagnostic_progress, user_answers | PRODUCT | Нет immutable generation context; scope сейчас user_id. |

### Выводы storage.py

- user_answers и diagnostic_progress имеют user_id как PK; SELECT/UPSERT/DELETE используют только user_id.
- get_user, save_user, complete_diagnostic, save_progress, get_progress, delete_progress, delete_user не принимают immutable UserDataContext/generation_id.
- complete_diagnostic атомарно сохраняет профиль и удаляет progress, но транзакционная атомарность не обеспечивает generation isolation.
- init_db содержит DDL/миграции и является startup maintenance path; destructive/expand migration должна оставаться под отдельным migration gate.
- delete_user — legacy helper, удаляет только профиль/progress и не является полной privacy/deletion saga.

## 3. Полный inventory commercial_storage.py

| Строка | Функция | SQL tables | Класс | Context/fence
|---:|---|---|---|---|
| 24 | utc_now | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 28 | _iso | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 32 | init_commercial_db | task_reminders, action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments, ai_usage | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 345 | create_payment_intent | payment_user_locks, payment_intents | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 397 | mark_payment_intent_failed | payment_intents | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 410 | get_payment_intent | payment_intents | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 419 | claim_payment_intent_for_checkout | payment_user_locks, payment_intents, subscriptions | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 517 | activate_subscription | payment_user_locks, payments, payment_intents, subscriptions, telegram_subscription_chains | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 733 | record_confirmed_payment_for_review | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 848 | list_confirmed_payment_reviews | confirmed_payment_reviews | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 872 | _payment_recovery_candidate | confirmed_payment_reviews, telegram_payment_events, payments, payment_intents | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 895 | _first_payment_recovery_mode | — | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 945 | prepare_payment_recovery_confirmation | a, payments, subscriptions, telegram_subscription_chains, payment_recovery_confirmations, confirmed_payment_reviews | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1018 | claim_payment_recovery_confirmation | payment_recovery_confirmations | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1035 | list_payment_recovery_confirmations | payment_recovery_confirmations | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1049 | release_payment_recovery_confirmation | payment_recovery_confirmations, confirmed_payment_reviews | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1067 | recover_confirmed_first_payment | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, payments, payment_intents, confirmed_payment_reviews, telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1264 | record_telegram_payment_event | a, telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1337 | get_telegram_payment_event | telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1351 | get_telegram_payment_event_status | telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1364 | mark_telegram_payment_event_review | telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1379 | mark_telegram_payment_event_processed | telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1403 | list_pending_telegram_payment_events | telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1418 | list_telegram_subscription_chains | telegram_subscription_chains | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1442 | get_telegram_subscription_chain | telegram_subscription_chains | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1453 | prepare_chain_cancel_confirmation | telegram_subscription_chains, subscription_cancel_confirmations | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1490 | claim_chain_cancel_confirmation | subscription_cancel_confirmations | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1523 | list_chain_cancel_confirmations | subscription_cancel_confirmations | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1538 | finish_chain_cancel_confirmation | subscription_cancel_confirmations | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1553 | mark_telegram_subscription_chain_cancelled | subscriptions, telegram_subscription_chains | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1584 | get_subscription | subscriptions | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1600 | get_subscription_for_cancellation | subscriptions | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 1611 | _plan_task_due_days | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 1634 | finalize_diagnostic | diagnostic_progress, user_answers, financial_snapshots, action_tasks, task_reminders, action_plan_revisions, plan_diagnostic_links | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 1852 | record_financial_snapshot | financial_snapshots | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 1880 | get_financial_snapshots | financial_snapshots | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 1891 | add_plan_tasks | action_tasks, task_reminders, action_plan_revisions | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 1964 | list_tasks | action_tasks | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 1974 | complete_task | action_tasks, task_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 1992 | _rebalance_overdue_tasks_in_transaction | action_tasks, task_reminders, task_schedule_events | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2069 | rebalance_overdue_tasks | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 2078 | reschedule_task | action_tasks, task_schedule_events, task_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2119 | get_repeatedly_rescheduled_tasks | action_tasks, task_schedule_events | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2139 | get_task_schedule_history | action_tasks, task_schedule_events | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2161 | get_plan_adherence | action_tasks | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2216 | task_progress | action_tasks | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2228 | get_plan_calendar | action_tasks | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2240 | get_plan_history | action_tasks, action_plan_revisions, plan_diagnostic_links | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2271 | get_archived_open_tasks | action_tasks | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2289 | carry_forward_archived_task | action_tasks, task_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2355 | _next_daily_reminder_at | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 2379 | get_reminder_settings | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2395 | get_reminder_interval_hours | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 2399 | _upsert_reminder_settings | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2412 | set_reminder_interval_hours | user_reminders, task_reminders, action_tasks | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2445 | set_reminder_timezone | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2467 | set_reminder_daily_time | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2489 | set_reminders | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2509 | get_due_reminders | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2521 | is_reminder_due | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2534 | advance_reminder | user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2553 | get_due_task_reminders | task_reminders, action_tasks, user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2569 | is_task_reminder_due | task_reminders, action_tasks, user_reminders | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2585 | advance_task_reminder | user_reminders, task_reminders, action_tasks | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 2606 | set_ai_consent | ai_consents | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 2617 | has_ai_consent | ai_consents | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 2624 | revoke_ai_consent | ai_consents | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 2630 | can_spend_ai_budget | ai_usage | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2649 | record_ai_cost | ai_usage | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2661 | begin_ai_request | ai_usage, ai_requests | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2724 | _finish_ai_request | ai_requests, ai_usage | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2789 | settle_ai_request_by_id | — | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2798 | fail_ai_request_by_id | — | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2804 | get_operational_queue_summary | — | OPERATIONAL/PURE | Нужна явная классификация service/maintenance boundary. |
| 2833 | list_pending_ai_requests | ai_requests | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2846 | prepare_ai_request_reconciliation | ai_requests, ai_request_reconciliation_confirmations | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2899 | claim_ai_request_reconciliation | ai_request_reconciliation_confirmations | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 2929 | reconcile_ai_request | ai_request_reconciliation_confirmations, ai_requests, ai_usage | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 3022 | reserve_ai_request | ai_usage | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 3072 | settle_ai_request | ai_usage | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 3090 | consume_ai_quota | ai_usage | MIXED AI QUOTA/COST | Разделить user quota (generation) и global spend (service-level). |
| 3117 | accept_terms | terms_acceptances | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 3129 | has_accepted_terms | terms_acceptances | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 3143 | save_expense_breakdown | expense_breakdowns | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 3179 | get_expense_breakdown | expense_breakdowns | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 3206 | cleanup_expired_expense_breakdowns | expense_breakdowns | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 3215 | delete_expense_breakdown | expense_breakdowns | PRODUCT | Нет immutable generation context; scope сейчас user_id. |
| 3222 | accept_privacy_consent | privacy_acceptances | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 3235 | has_privacy_consent | privacy_acceptances | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 3245 | revoke_privacy_consent | ai_request_reconciliation_confirmations, ai_requests, in | CONSENT_EVIDENCE | Mutable user_id projection; append-only evidence не доказано. |
| 3272 | delete_account_data | ai_request_reconciliation_confirmations, ai_requests, in, subscriptions | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3297 | mark_subscription_cancelled | payment_user_locks, telegram_subscription_chains, subscriptions | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3345 | sync_subscription_auto_renew | payment_user_locks, subscriptions, payments, telegram_subscription_chains | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3416 | get_payment_by_charge_id | payments, subscriptions | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3429 | mark_payment_refund_pending | payments, payment_user_locks | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3467 | mark_payment_refunded | payments, payment_user_locks, confirmed_payment_reviews, telegram_payment_events, subscriptions, telegram_subscription_chains | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3583 | _renewal_recovery_state | subscriptions, payments, telegram_subscription_chains | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3691 | prepare_payment_renewal_recovery_confirmation | payment_recovery_confirmations, confirmed_payment_reviews | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3724 | recover_confirmed_renewal_payment | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, confirmed_payment_reviews, telegram_payment_events | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3845 | has_unresolved_payment_activity | confirmed_payment_reviews, telegram_payment_events, payments | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3882 | record_orphan_star_payment_for_refund | payment_user_locks, payments | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |
| 3927 | reconcile_payment_event_as_processed | telegram_payment_events, payment_user_locks, payments, subscriptions, telegram_subscription_chains, confirmed_payment_reviews | PAYMENT | Отдельный bounded context; payment lock не lifecycle lock. |

## 4. Handler, FSM, worker и startup map

| Поверхность | Исходники/функции | Таблицы и side effects | Требуемый fence | Текущий вывод
|---|---|---|---|---|
| Диагностика | bot.py: cmd_start, persist_progress, start_diag, process_number, p_*; storage APIs; commercial_storage.finalize_diagnostic | user_answers, diagnostic_progress, financial_snapshots, action_tasks, task_reminders, action_plan_revisions, plan_diagnostic_links | Context capture при начале сценария; тот же generation на каждом шаге и финализации | Не fenced: user_id/FSM без generation_id.
| Профиль/планы/история | cmd_last_result, cmd_financial_history, show_progress, show_plan, calendar/history/task handlers | snapshots, tasks, revisions, links, schedule events, reminders | Scoped reads/mutations; immutable versioned snapshot | Не fenced; last_result пересчитывается текущей методикой.
| Paid FSM | expense/debt/savings wizard handlers в commercial.py | expense_breakdowns; FSM MemoryStorage drafts; subscription/privacy checks | Привязка FSM к generation при старте; exact context validation на каждом шаге и перед выдачей результата | Проверка consent/subscription есть, immutable generation binding отсутствует; stale FSM может пережить lifecycle boundary.
| Reminders | get_due_reminders, get_due_task_reminders, reminder_worker | user_reminders, task_reminders, action_tasks; Telegram sendMessage | Generation-bearing queue envelope, lease, pre-send/post-send fence, unknown-send reconciliation | Критический gap: daily queue возвращает только user_id; task queue возвращает task/user/content, но не generation. Recheck также user_id-based.
| AI | ask_ai; begin/reserve/settle/reconcile APIs | ai_consents, ai_usage, ai_requests; provider API; Telegram reply | Immutable context; pre-provider/post-provider/delivery fences; durable request journal; unknown outcome reconciliation | Критический gap: generation context отсутствует; user quota и global spend смешаны в ai_usage design.
| Payments | checkout, pre_checkout, successful_payment, subscription_updated, refund/cancel/recovery/admin handlers | payment_intents, payments, subscriptions, chains, event/review/confirmation tables; Telegram Stars API | Отдельный payment bounded context, exact charge/payload, reconciliation; не держать lifecycle lock на network | Payment lock защищает только payment mutations; retention/deletion policy ещё требует approval.
| Consent/delete | privacy handlers; accept/revoke/delete APIs | privacy_acceptances, terms_acceptances, ai_consents, product tables, selected payment rows | Append-only consent evidence; close intent + deletion ledger; serialize revoke/delete against all writers | Критический gap: mutable user_id projections; direct deletes без generation coordinator/ledger.
| Startup/workers | main.py run_workers/main; init_commercial_db; reminder_worker | schema init, worker tasks, polling | Startup recovery/deletion replay gate before product workers | Не реализовано в source snapshot; recovery coordinator отсутствует.

## 5. Ключевые cross-cutting findings

1. Runtime generation integration отсутствует: generation_models.py и generation_repository.py существуют как foundation contracts, но существующие storage APIs/handlers не принимают immutable UserDataContext.
2. PRODUCT tables используют user_id или составные ключи с user_id; одного добавления generation_id недостаточно. Нужны composite PK/FK/unique constraints и scoped joins/upserts/deletes.
3. Reminder queue теряет generation identity. Due recheck по user_id не может отвергнуть устаревшую задачу после revoke/delete/re-consent. Telegram send — внешний неидемпотентный side effect.
4. AI quota/cost: персональные quota/history должны стать generation-scoped; global provider spend/budget — service-level aggregate, который не удаляется и не сбрасывается при новом поколении.
5. Paid expense/debt/savings drafts хранятся в aiogram FSM MemoryStorage. Проверки consent/subscription на шагах полезны, но не заменяют immutable generation binding и fence перед выдачей результата.
6. payment_user_locks — отдельная payment concurrency boundary, не generation mutex. Не удерживать её на протяжении Telegram API вызовов.
7. AI provider и Telegram send могут завершиться неизвестным исходом после timeout. Нужны journal/reconciliation и запрет blind retry.
8. privacy_acceptances, ai_consents, terms_acceptances — mutable/current-state user_id keyed records; append-only grant/revoke history и evidence retention в текущем коде не доказаны.
9. revoke_privacy_consent удаляет PRODUCT/consent и отдельные payment-intent/recovery rows, но не terms_acceptances; delete_account_data удаляет terms_acceptances, сохраняет payment ledger и локально отменяет subscription. Различия должны быть явно закреплены policy.
10. Telegram chat history и provider logs находятся вне локальной DB; локальная deletion функция их не удаляет.

## 6. Приоритеты реализации

| Приоритет | Gap | Критерий закрытия
|---|---|---|
| P0 | Context-bound repository API для всех PRODUCT tables | Нет user_id-only product CRUD; exact-context mismatch tests.
| P0 | Reminder queue/delivery fence | generation envelope + lease + pre/post send checks + approved unknown-send policy.
| P0 | AI request lifecycle | user quota generation-scoped; global budget service-level; provider journal/fences/reconciliation.
| P0 | Revoke/delete lifecycle | coordinator + durable journal + deletion ledger + startup replay before workers.
| P1 | FSM binding | generation_id captured at wizard start and validated on every step/result.
| P1 | Composite ownership migration | PK/FK/unique/indexes; legacy rows quarantined or explicitly mapped after approval.
| P1 | Consent/payment boundary | approved evidence retention and payment retention policy.
| P1 | Full caller graph | import/call graph across remaining modules/tests and manual dynamic-SQL review.

## 7. Completeness and limitations

- Complete at declaration level for the two fetched storage modules: every def declaration is listed.
- Not complete at repository level: exhaustive import/call graph across all modules/tests/dynamic callbacks has not been proven. Primary handler/worker/startup surfaces were inspected but not paired one-to-one with every storage API.
- SQL extraction is static and can miss dynamic SQL, helper indirection, triggers, implicit FK effects and backend-specific behavior.
- No tests, Actions, runtime Python, DB connection, DDL, migrations, live profiling, Infrlo, Neon, production, secrets, payment API or Telegram side effects were used.
- PR state/base/merge workflow and deployment were not changed. No product feature was removed, frozen or deferred.

## 8. Следующий пакет

G11: превратить inventory в machine-readable source-coverage contract: manifest функций/таблиц/context classes, pure validator против новых unclassified storage functions, synthetic fixtures для stale context, FSM, reminder envelope и разделения AI quota/global spend. Runtime tests остаются под существующим permission gate.