# Карта внедрения UserDataContext по исходным callsites

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статическая карта реализации; runtime-код, DDL и миграции не изменялись; тесты и GitHub Actions не запускались.

## 1. Назначение и границы

Документ связывает контракт из docs/user-data-context-implementation-spec.md с фактическими функциями и обработчиками текущего исходного кода. Это рабочая карта охвата, а не утверждение, что generation fence уже реализован.

Исходники, по которым составлена карта:

| Файл | Blob SHA |
|---|---|
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |

Если любой из этих файлов изменится до начала реализации, карту соответствующего файла необходимо сверить заново.

## 2. Предлагаемый целевой модульный контракт

### 2.1. Новые внутренние модули

- generation_models.py: frozen UserDataContext, валидируемый job envelope, типы generation state и operation intent.
- generation_repository.py: SQLite/PostgreSQL операции для generation rows, согласия и локальных intents; никакой бизнес-логики тарифов.
- generation_coordinator.py: единственная точка resolve/require/open/close и lock protocol.
- deletion_ledger.py: provider-neutral интерфейс независимого ledger и проверка receipts; реальные provider/key не выбираются этим документом.

Названия предварительные: перед созданием проверить существующие модули и избежать дублирования. Не добавлять локальный fallback, который делает вид, будто независимый ledger доступен.

### 2.2. Минимальный интерфейс

```python
@dataclass(frozen=True, slots=True)
class UserDataContext:
    user_id: int
    generation_id: str
    generation_no: int
    consent_version: str

resolve_active_context(user_id) -> UserDataContext
require_context_active(ctx, operation) -> None
create_generation_after_consent(user_id, consent_version, evidence) -> UserDataContext
prepare_generation_close(ctx, reason, idempotency_key) -> CloseIntent
complete_generation_close(intent_id, verified_ledger_receipt) -> None
```

Контекст создаётся один раз на сценарий. Storage API принимает его явно. Запрещено получать «текущее поколение» внутри каждого метода хранения: это способно незаметно переключить старую операцию на новое поколение.

## 3. Core storage — точный список методов

### 3.1. storage.py

| Функция | Текущее назначение | Требуемая правка при внедрении |
|---|---|---|
| get_user | чтение профиля | ctx, фильтр user + generation + active policy |
| _save_user_record | внутренний UPSERT профиля | ctx; новый generation-aware conflict key |
| save_user | запись профиля | ctx; не открывать транзакцию без fence |
| complete_diagnostic | совместимость/завершение диагностики | определить все callsites; передавать тот же ctx |
| save_progress | сохранение незавершённой диагностики | ctx; PK/UPSERT включают generation |
| get_progress | восстановление диагностики | ctx; никогда не читать прогресс другого поколения |
| delete_progress | удаление прогресса | ctx; точное поколение |
| delete_user | legacy удаление двух core-таблиц | оставить legacy-only; не использовать как account deletion и не обходить close saga |

Текущие PK user_answers(user_id) и diagnostic_progress(user_id) несовместимы с параллельным хранением нескольких поколений. Требуются expand/backfill/verify/contract миграции и отдельные SQLite/PostgreSQL проверки конфликтных ключей.

Внутренние миграционные функции _migrate_sqlite_money_schema, _migrate_postgres_money_schema и init_db не должны автоматически открывать/закрывать поколения. Их изменение допустимо только в рамках отдельной схемной миграции с безопасным rollback.

### 3.2. Диагностический путь в bot.py

| Функция / обработчик | Точка фиксации контекста |
|---|---|
| persist_progress | принимает ctx и сохраняет ответы в exact generation |
| start_diag | один раз resolve ctx; сохраняет generation envelope в FSM |
| p_income, p_essential, p_discretionary, p_debt, p_savings, p_overdue, p_tracking, p_budget, p_impulse, p_stability | общий валидатор FSM envelope + exact ctx перед обработкой каждого шага |
| process_number | получает ctx явно либо остаётся чистым парсером; не делает самостоятельный resolve |
| reject_duplicate_progress_message | duplicate check scoped к generation-bound progress |
| cmd_last_result | resolve один ctx; профиль, snapshots и tasks читаются в одном поколении |
| cmd_financial_history | только snapshots текущего активного поколения; история закрытых поколений не показывается без отдельной политики/consent |
| cmd_cancel | удаляет только временное состояние; не должен закрывать поколение |

Дополнительные входные команды cmd_start, cmd_privacy, cmd_accept_privacy_command, cmd_accept_privacy, cmd_revoke_privacy, confirm_privacy_revoke, cmd_delete_me, confirm_delete_me описаны в разделе 7, поскольку управляют consent/close, а не обычным CRUD.

## 4. PRODUCT storage — полный охват коммерческих методов

### 4.1. Диагностика, snapshots, планы и задачи

Все перечисленные методы должны принимать один и тот же ctx на весь пользовательский сценарий или транзакцию:

- finalize_diagnostic — центральная транзакция: profile/progress/snapshot/tasks/reminders/revision/link. Внутри транзакции проверить active generation и все ownership edges.
- record_financial_snapshot, get_financial_snapshots.
- add_plan_tasks, list_tasks, complete_task.
- _rebalance_overdue_tasks_in_transaction, rebalance_overdue_tasks.
- reschedule_task, carry_forward_archived_task.
- get_repeatedly_rescheduled_tasks, get_task_schedule_history, get_plan_adherence, task_progress, get_plan_calendar, get_plan_history, get_archived_open_tasks.

Для дочерних сущностей проверять всю цепочку:
- task → plan/revision → generation;
- task reminder → task → generation;
- schedule event → task → generation;
- plan diagnostic link → plan и snapshot одного поколения.

Одного совпадения user_id или наличия task UUID недостаточно. Перенос архивной задачи должен быть явной операцией: source generation остаётся источником истории, новая задача создаётся только в текущем active generation после отдельного решения о допустимости переноса.

### 4.2. Reminder settings и очередь

Методы, требующие ctx и generation-aware ключей:
- get_reminder_settings, get_reminder_interval_hours;
- set_reminder_interval_hours, set_reminder_timezone, set_reminder_daily_time;
- _upsert_reminder_settings, set_reminders;
- get_due_reminders, is_reminder_due, advance_reminder;
- get_due_task_reminders, is_task_reminder_due, advance_task_reminder.

Due item должен нести неизменяемые user_id + generation_id + generation_no + reminder/task ID + due_at + idempotency key. Не разрешать старому item получать новое поколение через lookup по user_id. Перед отправкой и после внешнего send применить согласованный send-intent/reconciliation protocol. Обычная повторная проверка перед send не закрывает race между close и Telegram API.

### 4.3. Расходы

- save_expense_breakdown, get_expense_breakdown, delete_expense_breakdown: ctx и generation-scoped запись.
- cleanup_expired_expense_breakdowns: системный TTL worker не обязан иметь пользовательский ctx, но каждая удаляемая строка должна сохранять generation lineage и подчиняться retention policy. Не удалять неистёкшие записи и не обходить close saga.

### 4.4. AI consent, квоты и запросы

Методы пользовательского consent/usage должны быть generation-aware:
- set_ai_consent, has_ai_consent, revoke_ai_consent;
- begin_ai_request, _finish_ai_request, settle_ai_request_by_id, fail_ai_request_by_id;
- reserve_ai_request, settle_ai_request, consume_ai_quota, record_ai_cost;
- list_pending_ai_requests, prepare_ai_request_reconciliation, claim_ai_request_reconciliation, reconcile_ai_request.

can_spend_ai_budget и глобальный сервисный spend — отдельный cumulative budget; его нельзя обнулять при закрытии пользовательского поколения. Персональная квота должна быть generation-scoped. ai_requests сохраняет immutable generation binding на весь внешний вызов и settlement. request_id не заменяет проверку generation ownership.

Отдельно проверить get_operational_queue_summary: агрегаты для оператора не должны случайно раскрывать финансовые пользовательские данные; при необходимости агрегировать без персональных значений.

### 4.5. Consent и terms projection

- accept_privacy_consent, has_privacy_consent, revoke_privacy_consent;
- accept_terms, has_accepted_terms.

Текущие projection таблицы keyed by user_id не являются append-only доказательной историей. Нужно разделить append-only consent evidence и generation-scoped current projection. Версия terms — самостоятельная юридическая цель и не должна автоматически совпадать с privacy consent. Отсутствие evidence = отказ, не legacy fallback.

## 5. Payment boundary — отдельный bounded context

Платёжные методы не получают generation fence механически. Они требуют отдельной owner/legal policy и анализа активного checkout:

- checkout/intents: create_payment_intent, mark_payment_intent_failed, get_payment_intent, claim_payment_intent_for_checkout;
- entitlement/renewal: activate_subscription, get_subscription, get_subscription_for_cancellation, sync_subscription_auto_renew, mark_subscription_cancelled;
- paid event/recovery: record_confirmed_payment_for_review, _payment_recovery_candidate, prepare_payment_recovery_confirmation, claim_payment_recovery_confirmation, release_payment_recovery_confirmation, recover_confirmed_first_payment, prepare_payment_renewal_recovery_confirmation, recover_confirmed_renewal_payment;
- Telegram event inbox: record_telegram_payment_event, get_telegram_payment_event, get_telegram_payment_event_status, mark_telegram_payment_event_review, mark_telegram_payment_event_processed, list_pending_telegram_payment_events;
- chain/cancel/refund: list_telegram_subscription_chains, get_telegram_subscription_chain, prepare_chain_cancel_confirmation, claim_chain_cancel_confirmation, list_chain_cancel_confirmations, finish_chain_cancel_confirmation, mark_telegram_subscription_chain_cancelled, get_payment_by_charge_id, mark_payment_refund_pending, mark_payment_refunded, has_unresolved_payment_activity, record_orphan_star_payment_for_refund, reconcile_payment_event_as_processed.

Требования:
1. Не удалять бухгалтерские/payment evidence автоматически при product generation close.
2. Не считать entitlement доказательством нового privacy consent.
3. Для checkout сохранить точное origin-generation reference, но определить отдельно retention и поведение уже начатого checkout при close.
4. Не менять точные charge-ID checks, idempotency, locks и two-step operator confirmations при внедрении.
5. Не повторять Telegram API вызов при неопределённом результате; применять существующий reconciliation workflow.
6. Текущая очистка payment_intents и payment_recovery_confirmations в privacy/delete path требует отдельной policy decision до рефакторинга.

## 6. Handler map — commercial.py

### 6.1. Публичные/платёжные handlers

terms, accept_terms_handler, accept_terms_callback, plans не должны создавать generation только ради показа публичной информации. Checkout handlers buy_plan_callback, _buy, buy_helper, buy_premium, validate_pre_checkout, subscription_updated, successful_payment, cancel_subscription, admin_refund и все admin recovery/reconciliation commands остаются в payment bounded context. На переходе между checkout и product access проверяется отдельная политика связи с generation.

Административные handlers (payment reconcile/review/recovery, chain cancellation, refund, AI request reconciliation) не должны подменять операторскую авторизацию generation context пользователя. Их права — отдельная admin authorization + exact record validation.

### 6.2. Paid product handlers

| Область | Handler/callsite | Контекст |
|---|---|---|
| Проверка доступа | _require_paid_followup, _require_expense_privacy_consent, _require_savings_plan_access, _require_debt_plan_access | принимать exact ctx; проверять privacy + subscription; AI consent отдельно |
| Расходы | start_expense_analysis, cancel_expense_analysis, view_expense_analysis, delete_saved_expense_analysis, finish_expense_analysis, collect_expense_category | ctx в FSM и на каждом шаге; completed report scoped |
| Накопления | start_savings_plan, cancel_savings_plan, collect_savings_target, collect_savings_current, collect_savings_contribution, finish_savings_plan | exact ctx на всё FSM-состояние; stale draft отвергается |
| Долги | start_debt_plan, cancel_debt_plan, collect_debt_income, collect_debt_essential, collect_debt_fixed_expenses, finish_debt_entries, collect_debt_item, collect_debt_strategy, finish_debt_plan | exact ctx на весь мастер; никаких поздних resolve |
| План/задачи | show_plan, show_plan_calendar, show_plan_history, show_archived_plan_tasks, carry_archived_task, show_task_schedule_history, mark_task_done, reschedule_plan_task, show_progress | единый ctx для каждого read/write; проверять ownership joins |
| Напоминания | reminders | изменение settings только для exact active generation |
| AI | ai_consent, ai_revoke, ask_ai | privacy ctx + отдельный AI consent; тот же request context до provider, settlement и delivery |

Чистые parser/formatter helpers (_parse_ruble_amount, parse_debt_line, parse_expense_line, _redact_question, formatting helpers) не должны сами разрешать контекст или обращаться к storage.

## 7. Consent/close orchestration — bot.py

- cmd_start: не открывает generation и не наследует consent; только показывает актуальное состояние/доступное действие.
- cmd_privacy: публичный текст; не создаёт generation.
- cmd_accept_privacy_command, cmd_accept_privacy: явное действие согласия; evidence фиксируется для нового generation только через coordinator + verified ledger receipt.
- cmd_revoke_privacy, confirm_privacy_revoke: сначала exact active ctx и durable close intent; после close — scoped cleanup и ясное сообщение о retention платежных/операционных записей.
- cmd_delete_me, confirm_delete_me: account deletion saga; durable intent до внешнего Telegram API; точный charge ID; при неизвестном результате не повторять слепо; product generation close отдельно от payment records.
- cmd_cancel: очищает только соответствующий FSM draft/сценарий; не закрывает generation.

Старый FSM после close должен быть инвалидирован. Новое согласие создаёт новый generation UUID; оно не реактивирует старые записи и не переносит старые FSM, планы, квоты, расходы или reminder settings.

## 8. Workers и startup — commercial.py / main.py

### reminder_worker

Текущий цикл выбирает due reminders по user_id/task и затем проверяет consent/subscription/time. Целевая реализация:
1. читать generation-bound due envelope;
2. проверять exact generation;
3. claim send-intent с idempotency key;
4. вызывать Telegram вне DB transaction;
5. записывать delivery result или unknown outcome;
6. не переключать envelope на новое поколение.

TTL cleanup cleanup_expired_expense_breakdowns остаётся отдельной retention job с generation-aware строками.

### main.py

main/startup:
- до запуска handlers/workers проверить generation schema version и migration state;
- до запуска любого пользовательского worker выполнить deletion-ledger replay и проверить checkpoint/receipt;
- при недоступном ledger, несовпадении checkpoint или неполной миграции не запускать product handlers/workers (fail closed);
- не запускать destructive migrations автоматически без отдельного deployment plan и backup/restore proof.
- run_workers должен сохранять supervision semantics; добавление coordinator не должно запускать второй polling/reminder worker.

## 9. Общие правила SQLite/PostgreSQL

1. Один бизнес-сценарий — один immutable ctx.
2. В каждой транзакции сначала lock/check generation, затем продуктовые строки, затем operation intent; payment lock domain отдельно.
3. PostgreSQL: row-level lock на точную generation row; корректный isolation/rowcount; не держать транзакцию во время HTTP.
4. SQLite: короткая write transaction (BEGIN IMMEDIATE где нужно), тот же logical invariant, ограниченное время lock и retry только для безопасных идемпотентных операций.
5. Все unique/PK/upsert keys должны включать generation там, где данные допускают повторное поколение.
6. Все JOIN, subquery, update/delete и bulk cleanup должны иметь ownership/generation semantics.
7. Для миграций expand → backfill → verify → contract; не делать разрушительный rewrite одной миграцией.
8. Не объявлять parity по fake PostgreSQL connection; требуется реальный read-only profile и разрешённые runtime integration tests после соответствующего окна/одобрения.

## 10. Реестр пакетов реализации и критерии приёмки

| Пакет | Состав | Критерий завершения |
|---|---|---|
| G0 — решения/ledger | provider, region, key custody, receipt contract, deletion policy, payment boundary | все owner/legal/security решения утверждены; независимый ledger доступен и проверен |
| G1 — foundation | models/repository/coordinator, schema, locks, operation intents | generation open/close state machine и concurrency contract работают в SQLite/Postgres |
| G2 — core profile | core tables, diagnostic FSM, finalize, last result/history | старый FSM не может читать/перезаписать новое поколение |
| G3 — plans/tasks | snapshots, plans, revisions, links, schedule events, archive/carry | все joins и CRUD scoped; cross-generation carry только по явной политике |
| G4 — reminders | settings, due envelope, send-intent, worker reconciliation | stale due item никогда не отправляет сообщение от нового поколения |
| G5 — consent | append-only evidence, privacy/terms/AI projections | revoke и re-consent имеют раздельные evidence и не наследуют доступ |
| G6 — paid product/AI | expenses, debt/savings FSM, AI quota/request/provider lifecycle | stale wizard/provider result не меняет/не раскрывает новое поколение |
| G7 — payments | checkout origin reference, pending intents, recovery/cancel/refund policy | платежные доказательства и entitlement не теряются и не переносятся ошибочно |
| G8 — deletion/restore | external ledger, close saga, replay, backup integration | после restore удалённое поколение не возвращается до старта приложения |
| G9 — parity/release | SQLite/Postgres migrations, indexes, query tests, real integration, rollback | все acceptance tests проходят; no unresolved critical issues |

Ни один пакет не считается выполненным только потому, что его спецификация написана. Код, схема, тесты, интеграция и безопасный rollout — отдельные доказательства.

## 11. Вопросы, блокирующие реализацию (не решать предположениями)

1. Какой независимый deletion ledger/provider и регион допустимы, кто хранит HMAC/encryption keys и как восстанавливается доступ?
2. Какова юридическая/учётная retention policy для payment intents, recovery confirmations, subscription chains и charge identifiers после revoke/delete?
3. Какова политика незавершённого checkout при закрытии generation и как не выдать старую подписку новому generation?
4. Какие категории задач разрешено переносить из архивного плана в новое поколение, если вообще разрешено?
5. Какие сроки и механизмы backup retention, deletion replay, RPO/RTO утверждены?
6. Как будет проводиться legacy backfill для пользователей с уже имеющимися профилями/согласиями, если production пока не содержит generation metadata?

До решения этих вопросов нельзя запускать destructive close/delete, включать generation fence частично или менять платёжный lifecycle.

## 12. Проверка и ограничения текущего результата

- Карта создана на основе статического чтения перечисленных SHA исходников и текущей спецификации.
- Это не доказательство полного обнаружения динамического SQL, всех runtime call paths, внешних callbacks или live schema.
- Дополнительный поиск по динамически собранным SQL, JOIN/subquery, cleanup и всех callsites остаётся отдельной проверкой перед implementation PR.
- Код и DDL не менялись; базы не подключались; миграции/backfill не запускались.
- Runtime tests и GitHub Actions не запускались.
- Production, Infrlo, Neon и секреты не затрагивались.
- PR #8 и merge workflow не изменялись.
