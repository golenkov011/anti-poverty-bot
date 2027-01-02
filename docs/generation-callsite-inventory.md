# Generation Fence — инвентаризация storage API и call sites

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Основа статического чтения:
- `storage.py` SHA `c09a051b452123071991cea517d53b124185d91b`
- `commercial_storage.py` SHA `b0a823cebfc5ed294a3828258175a1f857768c2e`
- `bot.py` SHA `e1e035661546697cdfb589c70104fbf21d64ebe9`
- `commercial.py` SHA `09f496b1bf98b6ab05451ef1773a2513f8d98253`
- `main.py` SHA `64856fc238d3542f00304d78e63886ea6d90741c`

Статус: inventory для проектирования; runtime не менялся, тесты не запускались. Список функций взят из актуальных файлов указанной ветки; перед реализацией требуется повторная проверка SHA и поиск всех call sites, включая тесты.

## 1. Критическая архитектурная граница

В текущем коде storage API в основном принимает `user_id`, а не request-scoped generation context. После включения поколений нельзя оставить старые API как публичные product API: они позволяют получить «текущее поколение» внутри функции и тем самым создать race при смене поколения между шагами одного сценария.

Целевой контракт:
- Product API принимает `UserDataContext` явно.
- Контекст создаётся один раз на входе пользовательского сценария.
- Все SQL reads/writes используют `user_id + generation_id`.
- Проверка `state='active'` выполняется в том же согласованном lock/transaction protocol, что и запись.
- Workers/FSM/callbacks несут исходный `generation_id`; новый active generation не подставляется автоматически.
- Payment/operational API остаются отдельным bounded context.

## 2. Базовое хранилище — `storage.py`

| Функция | Текущее назначение | Обязательное изменение |
|---|---|---|
| `init_db` | Создаёт profile/progress schema | Migration runner + generation schema; startup block при незавершённой миграции |
| `get_user(user_id)` | Читает профиль по user_id | `get_user(ctx)`; active-generation read fence |
| `_save_user_record(conn, answers)` | UPSERT по PK user_id | Внутренний helper получает ctx; UPSERT generation-scoped |
| `save_user(answers)` | Запись профиля | ctx обязателен |
| `complete_diagnostic(answers)` | Сохраняет профиль и удаляет progress | Одна транзакция с generation fence для обоих действий |
| `save_progress(...)` | Сохраняет FSM progress | ctx + generation scoped key; не принимать старый FSM |
| `get_progress(user_id)` | Читает progress | ctx + active state |
| `delete_progress(user_id)` | Удаляет progress | ctx + generation predicate |
| `delete_user(user_id)` | Legacy helper удаляет профиль/progress | Оставить явно legacy/internal либо удалить после call-site migration; не использовать для полного account deletion |

Handler mapping:
- `bot.py:require_current_privacy_consent` — должен вернуть/передать ctx, а не только bool.
- `bot.py:persist_progress` — сохранить generation context в FSM и передать его storage.
- `bot.py:cmd_start`, `start_diag`, все `p_*` шаги — проверять, что FSM context generation всё ещё active.
- `bot.py:cmd_last_result`, `cmd_financial_history` — читать snapshot/profile только текущего разрешённого поколения.
- `bot.py:cmd_revoke_privacy`, `confirm_privacy_revoke`, `cmd_delete_me`, `confirm_delete_me` — перейти на durable close saga; не вызывать прямую очистку без generation ID.

## 3. Product storage — `commercial_storage.py`

### 3.1. Диагностика, snapshots, планы и задачи

| Функции | Обязательное изменение |
|---|---|
| `finalize_diagnostic` | ctx; atomic profile/snapshot/task plan write scoped to same generation |
| `record_financial_snapshot`, `get_financial_snapshots` | ctx; snapshot reads never cross generation |
| `add_plan_tasks`, `list_tasks`, `complete_task` | ctx; task ID plus generation ownership |
| `_rebalance_overdue_tasks_in_transaction`, `rebalance_overdue_tasks` | ctx; worker rebalance only active generation |
| `reschedule_task`, `carry_forward_archived_task` | ctx; optimistic update also checks generation |
| `get_repeatedly_rescheduled_tasks`, `get_task_schedule_history` | ctx; schedule events scoped to generation |
| `get_plan_adherence`, `task_progress`, `get_plan_calendar`, `get_plan_history`, `get_archived_open_tasks` | ctx; all aggregates and archive queries scoped |
| plan/revision/link helper queries inside these functions | generation_id must agree across task, plan, snapshot, revision |

### 3.2. Reminders

| Функции | Обязательное изменение |
|---|---|
| `get_reminder_settings`, `get_reminder_interval_hours` | ctx; settings per generation |
| `_upsert_reminder_settings` | ctx; unique key includes generation_id |
| `set_reminder_interval_hours`, `set_reminder_timezone`, `set_reminder_daily_time`, `set_reminders` | ctx; no update to closed generation |
| `get_due_reminders`, `get_due_task_reminders` | return generation context with each row; exclude non-active generations |
| `is_reminder_due`, `is_task_reminder_due` | ctx; check generation state |
| `advance_reminder`, `advance_task_reminder` | ctx; conditional update by generation |
| `cleanup_expired_expense_breakdowns` | отдельная задача; cleanup only expired row in its generation |

Handler/worker mapping:
- `commercial.py:reminders` — capture ctx at command start.
- `commercial.py:reminder_worker` — check generation immediately before send; a row fetched earlier is not authorization to send.
- `main.py:run_workers/main` — after ledger replay and migration gate, only then start polling and reminder worker.

### 3.3. AI and paid financial features

| Функции | Обязательное изменение |
|---|---|
| `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent` | ctx; AI consent generation-scoped and separate from privacy consent |
| `can_spend_ai_budget`, `record_ai_cost`, `begin_ai_request` | ctx; budget and reserve per generation |
| `_finish_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id` | request must retain generation_id; no settlement into new generation |
| `get_operational_queue_summary`, `list_pending_ai_requests` | admin operations remain read-only; expose minimal identifiers, no prompt content |
| `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation`, `reconcile_ai_request` | confirmation must match exact request generation and immutable request record |
| `reserve_ai_request`, `settle_ai_request`, `consume_ai_quota` | ctx; no user_id-only budget updates |
| `accept_terms`, `has_accepted_terms` | generation + separate retention policy |
| `save_expense_breakdown`, `get_expense_breakdown`, `delete_expense_breakdown` | ctx; replace user_id PK with generation-scoped uniqueness |

Handler mapping:
- `commercial.py:_require_paid_followup`, `_require_expense_privacy_consent`, `_require_savings_plan_access`, `_require_debt_plan_access` — должны получать один ctx и не вычислять новый на каждом шаге.
- Expense/debt/savings FSM states — сохраняют generation_id; каждый ответ проверяет active state.
- `commercial.py:ask_ai` — до provider call проверяет ctx; после provider response проверяет тот же ctx повторно, до settlement и отправки пользователю.

## 4. Payment и operational bounded context

Следующие функции не должны механически требовать product generation context:
- Checkout/payment: `create_payment_intent`, `mark_payment_intent_failed`, `get_payment_intent`, `claim_payment_intent_for_checkout`, `activate_subscription`.
- Payment review/recovery/inbox: `record_confirmed_payment_for_review`, `prepare_payment_recovery_confirmation`, `claim_payment_recovery_confirmation`, `recover_confirmed_first_payment`, `record_telegram_payment_event`, `mark_telegram_payment_event_review`, `mark_telegram_payment_event_processed`, reconciliation helpers.
- Subscription/chain: `get_subscription`, `get_subscription_for_cancellation`, `list_telegram_subscription_chains`, `get_telegram_subscription_chain`, `mark_subscription_cancelled`, `sync_subscription_auto_renew`, chain cancellation helpers.
- Refunds: `get_payment_by_charge_id`, `mark_payment_refund_pending`, `mark_payment_refunded`, orphan payment/refund reconciliation helpers.

Но отдельная policy требуется для checkout, начатого в старом generation:
- Сохранить generation_id в payment intent как неизменяемую ссылку происхождения, если нужно определить судьбу checkout после close.
- После close старый payment event не должен автоматически активировать продуктовый доступ в новом generation.
- Платёж может быть признан и сохранён как payment fact; entitlement grant требует отдельного правила.
- Refund/cancel/reconciliation остаются точными по charge_id/chain и не должны затрагивать соседнюю цепочку.
- Retention/payment privacy review остаётся обязательным; payment data не является анонимной автоматически.

## 5. Main startup и workers

Текущий startup в `main.py` вызывает `init_db()` и `init_commercial_db()` до создания Telegram Bot session, затем запускает polling и reminder worker совместно.

Целевой порядок:
1. Проверить конфигурацию storage и schema migration status.
2. Выполнить безопасные миграции, разрешённые для текущего release.
3. Подключить независимый ledger и проверить ключевые версии/checkpoint.
4. Выполнить deletion replay в изолированном startup gate.
5. Проверить отсутствие product rows в закрытых поколениях и отсутствие unresolved mandatory intents.
6. Только после Go открыть Telegram polling и workers.

Если ledger или replay недоступен, приложение не начинает polling. Нельзя «временно пропустить» replay.

## 6. Порядок реализации API

1. Добавить GenerationRepository и неизменяемый UserDataContext; сначала unit contract tests.
2. Добавить schema expand и migration ledger без включения enforcement.
3. Перевести `storage.py` profile/progress APIs.
4. Перевести diagnostic/snapshot/plan/task APIs.
5. Перевести reminder APIs и worker.
6. Перевести AI/expense/terms/consent APIs и handlers.
7. Отдельно согласовать payment intent origin/entitlement policy; payment journals не переделывать автоматически.
8. Добавить startup replay gate.
9. Включать mandatory fence только после backfill/parity/fault-injection/restore acceptance.

## 7. Что пока не подтверждено

- Полный перечень SQL call sites в тестах и вспомогательных скриптах; перед реализацией обязателен repository-wide audit.
- Все внешние/административные пути, где user_id поступает из сохранённой payment event или reconciliation record.
- Фактические row counts и схема всех существующих локальных/Neon БД; их нельзя выводить из исходников.
- Выбор независимого ledger provider и key management.
- Точная политика payment intent, entitlement и сроков хранения после privacy revoke/account delete.

Никакие runtime API не менялись в рамках этого inventory.
