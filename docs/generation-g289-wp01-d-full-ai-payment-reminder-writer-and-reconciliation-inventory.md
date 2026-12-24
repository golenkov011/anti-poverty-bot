# G289 — WP01-D: полный инвентарь AI, payment и reminder writers, admin reconciliation и cleanup

Дата: 2026-12-24  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `6e776c488c5dd687282c854a0bb988da56f46b03` (G288)  
Тип работы: только чтение исходников и документация. Код, тесты, схемы, БД, provider API и production не изменялись.

## 1. Цель и границы

G289 расширяет G288 от пользовательских callsites к полному инвентарю фактических writers и административных/фоновых путей для следующих групп:

- AI: `ai_consents`, `ai_usage`, `ai_requests`, `ai_request_reconciliation_confirmations`;
- платежи: checkout intents, payment rows, Telegram payment inbox/reviews, subscription rows/chains, recovery/cancellation confirmations, per-user payment lock;
- напоминания и задачи: `user_reminders`, `task_reminders`, `action_tasks`, task schedule events и plan refresh;
- cleanup/startup maintenance, способные затрагивать перечисленные данные.

Инвентарь ограничен доступным деревом репозитория и просмотренными файлами. Он фиксирует прямые SQL callsites и прямые Python callers; это не доказывает отсутствие динамических/внешних callers за пределами просмотренного дерева.

## 2. Source baseline и fingerprints

Все файлы прочитаны из указанного branch ref; SHA ниже — blob SHA фактически полученного содержимого:

| Файл | Blob SHA | Роль |
|---|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | legacy SQL writers для AI, платежей, задач и напоминаний |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Telegram handlers, admin reconciliation, AI provider call и reminder worker |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | privacy revoke/account deletion handlers, diagnostic finalization caller |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | application entrypoint |
| `app/polling.py` | `7d5a01fedcbc110ea26598781260886ea6d90741c` | polling lifecycle |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | base diagnostic/account storage |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | provider adapter surface |

Дополнительно просмотрено дерево репозитория на G288 HEAD: в текущем дереве нет отдельного payment/AI cleanup worker или отдельного административного worker-модуля. Основные admin handlers и reminder worker находятся в `commercial.py`.

## 3. AI writer и reconciliation inventory

### 3.1 Активный пользовательский путь

`commercial.py:3486-3633` (`ask_ai`):

1. отдельно читает privacy consent, subscription и AI consent;
2. проверяет лимиты/конфигурацию и профиль;
3. вызывает `begin_ai_request` до provider invocation;
4. выполняет `answer_financial_question` вне DB transaction;
5. после подтверждённого provider success вызывает `settle_ai_request_by_id`;
6. при неоднозначной provider exception оставляет reservation для ручной сверки, не освобождая его автоматически.

Прямой активный storage caller для этого пути — `begin_ai_request` и `settle_ai_request_by_id`. В просмотренных runtime-файлах не найдено прямых callers для legacy `record_ai_cost`, `reserve_ai_request`, `settle_ai_request` и `consume_ai_quota`; эти функции остаются дополнительными публичными storage writers, но их текущая runtime-активность не подтверждена.

### 3.2 Текущие AI writers

| Writer | SQL / lock behavior | Прямой caller / статус |
|---|---|---|
| `set_ai_consent` | upsert в `ai_consents`, commit; отдельного fence/lock нет | `commercial.py:3460-3468` |
| `revoke_ai_consent` | delete только из `ai_consents`, commit; quota/request rows не затрагивает | `commercial.py:3480-3482` |
| `begin_ai_request` | PostgreSQL: transaction advisory lock по месячному ключу; SQLite: `BEGIN IMMEDIATE`; upsert `ai_usage`, затем insert `ai_requests`, commit | `commercial.py:3590` |
| `_finish_ai_request` | PostgreSQL: `ai_requests ... FOR UPDATE`; затем update `ai_usage`; затем CAS update `ai_requests`; commit | Через `settle_ai_request_by_id` / `fail_ai_request_by_id`; активный settlement caller — `commercial.py:3621` |
| `prepare_ai_request_reconciliation` | PostgreSQL: lock request row; затем read/upsert confirmation; SQLite: immediate write transaction; commit | Admin `/ai_request_review`, `commercial.py:1638-1674` |
| `claim_ai_request_reconciliation` | conditional update confirmation pending→processing; отдельная короткая транзакция | Admin `/confirm_ai_request_review`, `commercial.py:1675-1749` |
| `reconcile_ai_request` | PostgreSQL lock order: `ai_requests FOR UPDATE` → `ai_request_reconciliation_confirmations FOR UPDATE` → `ai_usage FOR UPDATE`; update usage → request → confirmation; commit | Admin confirmation handler вызывает reconciliation после claim |
| `record_ai_cost` | update `ai_usage`; commit | Прямой caller в просмотренных runtime-файлах не найден |
| `reserve_ai_request` | monthly advisory lock / SQLite immediate transaction; upsert `ai_usage`; commit; не создаёт `ai_requests` | Прямой caller не найден |
| `settle_ai_request` | update `ai_usage`; commit; не использует request ledger | Прямой caller не найден |
| `consume_ai_quota` | upsert/update `ai_usage`; commit | Прямой caller не найден |

Ключевые ranges: `commercial_storage.py:2793-2815`, `2817-2910`, `2911-2990`, `3020-3208`, `3209-3303`.

### 3.3 Дополнительный lock-cycle candidate: admin reconciliation vs privacy revoke

В G288 уже подтверждён условный цикл между `_finish_ai_request` и удалением `ai_usage`/`ai_requests`. G289 обнаруживает ещё один текущий путь, участвующий в той же области:

- `reconcile_ai_request`: PostgreSQL захватывает request row, затем reconciliation-confirmation row, затем usage row — порядок **R → C → U** (`commercial_storage.py:3131-3205)).
- `revoke_privacy_consent`: сначала удаляет связанные `ai_request_reconciliation_confirmations`, затем в порядке списка удаляет `ai_usage`, а после него `ai_requests` — порядок **C → U → R** (`commercial_storage.py:3432-3456)).
- `delete_account_data` использует тот же порядок удаления confirmation → usage → requests (`commercial_storage.py:3459-3482)).

Если одна и та же request/confirmation/usage тройка существует и обе транзакции пересекаются, возможен wait cycle: reconciliation держит R и ждёт C; revoke/delete держит C (и/или U) и затем ждёт R. Это **source-supported conditional deadlock candidate**, а не runtime reproduction. Наличие конкретных matching rows, PostgreSQL timing и реальная воспроизводимость не проверялись.

Отдельно, `prepare_ai_request_reconciliation` также начинает с блокировки request row, а затем upsert-ит confirmation. Поэтому его конфликт с удалением confirmation/request требует включения в будущую PostgreSQL concurrency acceptance matrix.

### 3.4 Consent TOCTOU и legacy quota bypass

- `ask_ai` проверяет согласия отдельно до reservation/provider call; `revoke_ai_consent` удаляет только consent row и не использует authorization fence. Между проверкой и provider invocation остаётся TOCTOU window.
- Legacy `reserve_ai_request`/`settle_ai_request`/`consume_ai_quota`/`record_ai_cost` меняют aggregate `ai_usage` без durable per-request lifecycle. Runtime callers для них в просмотренных файлах не найдены, поэтому считать их активным путём нельзя; однако до удаления/закрытия API они остаются альтернативными writers, которые нужно либо мигрировать, либо явно quarantine.
- Месячный advisory lock в reservation path защищает конкурентные reservation checks, но не является per-user authorization fence и не сериализует revoke/provider dispatch.

## 4. Payment writer и admin/recovery inventory

### 4.1 Текущие writers и per-user payment lock

Основные mutating пути в `commercial_storage.py`:

| Writer / operation | Текущая транзакционная последовательность | Caller / примечание |
|---|---|---|
| `create_payment_intent` | insert/lock `payment_user_locks` → PostgreSQL `FOR UPDATE` → expire/check/insert `payment_intents` | `commercial.py:656` |
| `claim_payment_intent_for_checkout` | payment lock → intent state checks/conditional update | `commercial.py:776` |
| `activate_subscription` | payment lock → validate intent/payment/chain/subscription → write payment, intent, subscription and chain | `commercial.py:919` |
| `record_confirmed_payment_for_review` | payment lock → inspect intent/duplicate charge → write payment/chain/review state | successful-payment/admin reconciliation callers |
| `mark_telegram_payment_event_processed` | read event; if pending, acquire payment lock; re-read event; update inbox state | `commercial.py:962` |
| `mark_subscription_cancelled` | payment lock → update subscription and matching chain | account-delete and cancellation synchronization |
| `sync_subscription_auto_renew` | payment lock → validate subscription/payment/chain → update subscription and chain | subscription update handler |
| `mark_payment_refund_pending` | read payment → payment lock → re-read payment → CAS status to refund_pending | `commercial.py:1433` |
| `mark_payment_refunded` | read payment → payment lock → re-read; update payment/subscription/review/event/chain rows | refund admin handler |
| `recover_confirmed_first_payment` | read confirmation; payment lock → confirmation `FOR UPDATE` → payment/intent/subscription/chain/review/event writes → delete recovery confirmation | `commercial.py:1994` |
| `recover_confirmed_renewal_payment` | read confirmation; payment lock → confirmation `FOR UPDATE` → subscription/chain/review/event writes → delete recovery confirmation | `commercial.py:3787` |
| `record_orphan_star_payment_for_refund` | payment lock → validate/insert refund-only payment row | `commercial.py:1356` |
| `reconcile_payment_event_as_processed` | read event; payment lock → re-read event → verify exact existing entitlement → update review/inbox | `commercial.py:3891` |

Important source ranges: `commercial_storage.py:345-732`, `733-847`, `1283-1589`, `3484-3599`, `3616-3769`, `3878-4173`.

The majority of payment entitlement writers converge on `payment_user_locks` first and then mutate payment/subscription/chain rows. Several methods perform an initial unlocked read before acquiring the per-user lock, but re-read the relevant payment/event/confirmation after lock acquisition. That pattern is not equivalent to holding the lock across the initial read; correctness depends on the later revalidation.

### 4.2 Admin review/confirmation queues are separate transactions

Payment admin workflows have multiple transaction boundaries:

- first-payment recovery: prepare confirmation (`prepare_payment_recovery_confirmation`) → claim confirmation (`claim_payment_recovery_confirmation`) → recover under payment lock (`recover_confirmed_first_payment`);
- renewal recovery: prepare → claim → recover under payment lock;
- subscription-chain cancellation: prepare/claim cancellation confirmation; provider cancellation occurs in the Telegram handler; local chain/subscription update and confirmation finish happen separately;
- payment inbox review: mark event for review, then separate admin reconciliation or manual recovery;
- refund: set `refund_pending`, query Telegram history if previous outcome is uncertain, call Telegram refund, then finalize local state.

Admin handlers are in `commercial.py:1017-1253`, `1329-1528`, `1750-2228`, `3714-3909`.

The prepare/claim functions for payment recovery and chain cancellation do not consistently acquire `payment_user_locks`. Their final entitlement mutations generally do, but confirmation-row lifecycle and account deletion can overlap outside that lock.

### 4.3 Payment external effects and current gaps

`admin_refund` performs Telegram history checks, `edit_user_star_subscription`, and `refund_star_payment` outside storage transactions. It writes `refund_pending` before the refund call and later reconciles/finalizes the result. This is a useful uncertainty marker, but it is not the approved generic `ExternalOperation` protocol: the current caller does not use `ExternalOperationCoordinator`, a canonical provider lease, or the approved fence+dispatch-marker transaction.

Account deletion in `bot.py:688-735` may call Telegram subscription cancellation, then `mark_subscription_cancelled`, then `delete_account_data`. The external call is outside the DB transaction. It is not protected by one transaction/lease spanning authorization and dispatch.

### 4.4 Payment lock bypass / deletion race

`delete_account_data` deletes user-owned payment intents and payment recovery confirmations and updates the subscription row, but it does not acquire `payment_user_locks` (`commercial_storage.py:3459-3482`). Several concurrent payment writers do acquire that lock. Thus account deletion is a current writer that bypasses the common payment serialization point.

This is not evidence of a P/F deadlock. It is a lock-coverage gap and a possible state race between deletion and checkout/activation/recovery/cancellation. The exact winner and resulting state depend on overlap and statement ordering; no runtime concurrency test was performed.

Other payment tables intentionally retained by account deletion include payment history, Telegram payment events/reviews and subscription-chain history. Their retention policy remains subject to the unresolved legal/retention decisions.

## 5. Reminder and task writer inventory

### 5.1 Reminder settings and dispatch

Storage writers:

- `set_reminder_interval_hours`, `set_reminder_timezone`, `set_reminder_daily_time`: read settings and update task reminder schedule and/or user settings.
- `set_reminders`: upsert `user_reminders` enabled/disabled state.
- `advance_reminder`: update next due time for user-level reminders.
- `advance_task_reminder`: update task reminder next_at/last_sent_at, conditional on task still being open.
- task creation/finalization writers insert `task_reminders`; task completion disables the reminder; reschedule/rebalance updates reminder schedule.
- `get_due_reminders`, `get_due_task_reminders`, `is_reminder_due`, `is_task_reminder_due` are reads, not claims.

The only active reminder dispatcher found is `commercial.py:3635-3713` (`reminder_worker`). It reads due rows, checks privacy consent, subscription and due state, then sends Telegram messages, then advances the reminder. No durable occurrence claim, UserAuthorizationFence lock/version check, or ExternalOperation RUNNING marker is used by this current worker.

### 5.2 Reminder TOCTOU and deletion-resurrection edge

The worker's final eligibility read and Telegram send are separate operations. Consent revoke, subscription expiry, reminder disable, task completion or reschedule can occur after the last check and before `send_message`. This remains a source-confirmed TOCTOU window.

Additional deletion edge: when the worker sees missing privacy consent, it calls `set_reminders(user_id, False)`. Full privacy revoke deletes `user_reminders` and `task_reminders`; because `set_reminders(False)` is an upsert, a worker iteration holding a stale due-user list can recreate a disabled `user_reminders` row after the revoke transaction. This does not prove a reminder will be sent, but it means the current worker can recreate a deleted settings row. The same disable-upsert occurs when subscription is absent.

### 5.3 Task/plan writers

Legacy task writers include:

- `finalize_diagnostic`: archives old tasks, disables old reminders, inserts new `action_tasks` and `task_reminders`, plan revision and diagnostic link (`commercial_storage.py:1821-2038`);
- `add_plan_tasks`: archives/rebuilds tasks and reminders (`2078-2150`);
- `complete_task`: update task status, then disable its reminder (`2161-2178`);
- `reschedule_task`: CAS-like update of task due date, then update reminder and insert schedule event (`2265+`);
- `rebalance_overdue_tasks`: updates task due date, reminder and schedule event in one legacy transaction;
- carry-forward/plan management writers insert new task and reminder rows;
- startup `init_commercial_db` backfills reminders for open tasks and updates legacy `action_tasks.plan_id`.

The direct runtime callers found include diagnostic finalization in `bot.py:1094`, task completion/reschedule and plan rebuild in `commercial.py`. These legacy paths use `get_db()`; they do not call the newer ProductRepository/GenerationRepository UoW protocols or the approved global fence-first composition.

## 6. Cleanup and maintenance inventory

- The reminder worker calls `cleanup_expired_expense_breakdowns()` once per polling iteration (`commercial.py:3635+`); that cleanup deletes only expired rows from `expense_breakdowns` (`commercial_storage.py:3393-3399`). It does not clean AI, payment, subscription or reminder tables.
- `get_operational_queue_summary()` is read-only and counts payment/AI/recovery queues (`commercial_storage.py:2991-3018`).
- No AI reservation auto-expiry/release worker was found. Reserved AI requests remain for admin reconciliation; automatic release is intentionally not present in the inspected path.
- No payment inbox/recovery cleanup worker was found. Payment events/reviews/recovery confirmations remain in admin queues or are finalized by explicit handlers.
- `init_commercial_db()` performs startup schema checks/additive column changes, task reminder backfill and legacy task plan_id backfill. It is a startup maintenance writer, not a periodic cleanup job (`commercial_storage.py:32-344`).

## 7. Consolidated lock and transaction-order register

| Path | Observed resource order | Assessment |
|---|---|---|
| AI reservation | monthly advisory lock → `ai_usage` → insert `ai_requests` | reservation serialization only; not a user authorization fence |
| AI settle/fail | `ai_requests` → `ai_usage` | matches request-first direction |
| AI admin reconciliation | `ai_requests` → reconciliation confirmation → `ai_usage` | adds C resource to request-first path |
| Privacy revoke/account delete | reconciliation confirmation delete → `ai_usage` delete → `ai_requests` delete | reverse order against admin reconciliation; conditional cycle candidate |
| Payment entitlement writers | `payment_user_locks` → payment/intent/subscription/chain/review/event rows (method-specific) | common serialization point for many, not all, writers |
| Account deletion | payment recovery confirmations/payment intents → subscription update; no payment lock | payment lock-coverage gap, not proven deadlock |
| Reminder dispatch | due-list read → consent/entitlement/due reads → Telegram send → advance write | TOCTOU; no occurrence claim or external-operation marker |
| Task lifecycle | task row(s) → reminder row(s) → schedule event (where applicable) | legacy transaction; no shared fence/generation lock shown |

No global lock order is established by this inventory. In particular, it does not prove safety of all combinations of payment confirmation, account deletion, AI reconciliation, privacy revoke, reminder dispatch and task mutation.

## 8. Corrections and dispositions relative to G288

1. AI lock-cycle analysis is expanded: admin reconciliation introduces a request→confirmation→usage path that can conflict with privacy/account deletion's confirmation→usage→request deletion order.
2. Payment deletion is explicitly classified as a writer bypassing `payment_user_locks`; this remains a race/coverage gap, not a demonstrated lock cycle.
3. Payment admin prepare/claim/recover workflows are separated into their actual transaction boundaries; the final entitlement write lock does not serialize the entire operator workflow or provider effect.
4. Reminder worker can recreate a disabled `user_reminders` row after privacy deletion when processing a stale due list; this is a deletion-resurrection edge in addition to the previously documented send TOCTOU.
5. The only observed periodic cleanup is expense-breakdown expiry. AI/payment queues are not automatically purged or auto-released by a background cleanup worker.

## 9. What this document does not establish

- No PostgreSQL concurrency/deadlock test was run and no deadlock was reproduced.
- No SQLite stress test, provider call, Telegram API call, DB/Neon operation, compile, test execution or production operation was performed.
- No proof of global lock-order safety, atomic consent revocation, exactly-once Telegram delivery, payment idempotency across every admin path, or account-deletion serialization is claimed.
- Approved architecture decisions remain target contracts; this document records current legacy source behavior and does not implement those contracts.
- G289 does not close WP01-D or authorize code/schema/test changes.

## 10. Next documentation-only step

G290 should reconcile the newly discovered AI admin R→C→U cycle and reminder settings resurrection with the existing wait-for graph and acceptance matrix; enumerate exact lock-row and statement-level proof obligations; then refresh the payment deletion-vs-activation/recovery path map. Implementation remains blocked by separate owner approvals and schema/legal gates.
