# G90 — Caller-to-contract traceability matrix (G54 → target repositories/coordinators)

**Статус:** STATIC TRACEABILITY / NO RUNTIME CUTOVER  
**Дата:** 2026-12-23  
**Ветка:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Источник истины:** G54 JSON, blob SHA `a3d3d098596e01ec71d072239bd4268b3213db2f`; сверка с G80/G81/G89 и текущими Protocols.  
**Ограничения:** только статический разбор и документирование. Runtime-код, схемы, БД, тесты, компиляция, Actions, Neon, Infrlo, Telegram, AI provider, production и PR workflow не запускались/не менялись.

## 1. Задача и контрольные числа

G90 переводит caller inventory в прикладную матрицу: для каждого storage API указан целевой repository/coordinator и отмечено, существует ли контракт. Это не доказательство миграции: все исходные G54 caller rows сохраняют статус NOT_CLOSED до фактического context propagation и runtime evidence.

| Класс | Строк | Вызовов |
|---|---:|---:|
| CONSENT_EVIDENCE | 18 | 19 |
| PRODUCT | 43 | 49 |
| PAYMENT | 65 | 74 |
| MIXED | 8 | 8 |
| OPERATIONAL | 6 | 6 |
| **Итого** | **140** | **156** |

G54 source blob hashes совпадают с текущими файлами, сверенными в G81; G90 использует точный G54 API/caller inventory.

## 2. Легенда статусов

- **CONTRACT_EXISTS** — интерфейсный метод существует в pure Protocol; concrete adapters/callers/runtime proof отсутствуют.
- **PARTIAL_CONTRACT** — есть часть primitives, но end-to-end coordinator/transaction/recovery API не завершён.
- **MISSING** — отдельный целевой контракт или метод ещё не создан.
- Ни один из этих статусов не означает, что caller уже переведён.

## 3. Матрица по bounded context

### CONSENT_EVIDENCE

| Legacy API | Вызов(ы) из G54 | Число вызовов | Целевой контракт | Статус |
|---|---|---:|---|---|
| `accept_privacy_consent` | cmd_accept_privacy | 1 | ConsentRepository.accept_privacy_consent | MISSING |
| `has_privacy_consent` | cmd_financial_history, cmd_last_result, cmd_start, require_current_privacy_consent, start_diag, _require_debt_plan_access, _require_expense_privacy_consent, _require_savings_plan_access, ai_consent, ask_ai, reminder_worker | 12 | ConsentRepository.get_current_privacy_consent | MISSING |
| `has_accepted_terms` | _buy, validate_pre_checkout | 2 | ConsentRepository.get_current_terms_acceptance | MISSING |
| `accept_terms` | accept_terms_callback | 1 | ConsentRepository.accept_terms | MISSING |
| `set_ai_consent` | ai_consent | 1 | AIConsentRepository.set_ai_consent / consent evidence append | MISSING |
| `revoke_ai_consent` | ai_revoke | 1 | AIConsentRepository.revoke_ai_consent / lifecycle fence | MISSING |

### PRODUCT

| Legacy API | Вызов(ы) из G54 | Число вызовов | Целевой контракт | Статус |
|---|---|---:|---|---|
| `delete_progress` | cmd_cancel | 1 | ProductRepository ProductUnitOfWork.delete_progress | CONTRACT_EXISTS |
| `get_financial_snapshots` | cmd_financial_history, p_stability, show_progress | 3 | ProductRepository ProductUnitOfWork.list_snapshots | CONTRACT_EXISTS |
| `get_user` | cmd_last_result, ask_ai, successful_payment | 3 | ProductRepository ProductUnitOfWork.get_user | CONTRACT_EXISTS |
| `list_tasks` | cmd_last_result, show_plan | 2 | ProductRepository ProductUnitOfWork.list_tasks | CONTRACT_EXISTS |
| `finalize_diagnostic` | p_stability | 1 | ProductRepository ProductUnitOfWork.finalize_diagnostic | CONTRACT_EXISTS |
| `save_progress` | persist_progress | 1 | ProductRepository ProductUnitOfWork.save_progress | CONTRACT_EXISTS |
| `get_progress` | start_diag | 1 | ProductRepository ProductUnitOfWork.get_progress | CONTRACT_EXISTS |
| `carry_forward_archived_task` | carry_archived_task | 1 | ProductPlanUnitOfWork.carry_forward_archived_task | CONTRACT_EXISTS |
| `delete_expense_breakdown` | delete_saved_expense_analysis | 1 | ExpenseBreakdownUnitOfWork.delete_expense_breakdown | CONTRACT_EXISTS |
| `save_expense_breakdown` | finish_expense_analysis | 1 | ExpenseBreakdownUnitOfWork.save_expense_breakdown | CONTRACT_EXISTS |
| `complete_task` | mark_task_done | 1 | ProductRepository ProductUnitOfWork.complete_task | CONTRACT_EXISTS |
| `get_plan_calendar` | mark_task_done, show_plan_calendar | 2 | ProductPlanUnitOfWork.get_plan_calendar | CONTRACT_EXISTS |
| `rebalance_overdue_tasks` | mark_task_done, show_plan_calendar | 2 | ProductPlanUnitOfWork.rebalance_overdue_tasks | CONTRACT_EXISTS |
| `task_progress` | mark_task_done, show_progress | 2 | ProductPlanUnitOfWork.get_task_progress | CONTRACT_EXISTS |
| `advance_reminder` | reminder_worker | 2 | ReminderCoordinator + ReminderQueueRepository.mark_delivered | PARTIAL_CONTRACT |
| `advance_task_reminder` | reminder_worker | 2 | ReminderCoordinator + ReminderQueueRepository.mark_delivered | PARTIAL_CONTRACT |
| `cleanup_expired_expense_breakdowns` | reminder_worker | 1 | ExpenseBreakdownUnitOfWork.cleanup_expired_expense_breakdown | CONTRACT_EXISTS |
| `get_due_reminders` | reminder_worker | 1 | ReminderQueueRepository.list_due_occurrences | PARTIAL_CONTRACT |
| `get_due_task_reminders` | reminder_worker | 1 | ReminderQueueRepository.list_due_occurrences | PARTIAL_CONTRACT |
| `is_reminder_due` | reminder_worker | 1 | ReminderCoordinator.authorize_delivery | PARTIAL_CONTRACT |
| `is_task_reminder_due` | reminder_worker | 1 | ReminderCoordinator.authorize_delivery | PARTIAL_CONTRACT |
| `set_reminders` | reminder_worker, reminders | 5 | ReminderSettingsUnitOfWork.save_reminder_settings | CONTRACT_EXISTS |
| `get_reminder_settings` | reminders | 2 | ReminderSettingsUnitOfWork.get_reminder_settings | CONTRACT_EXISTS |
| `set_reminder_daily_time` | reminders | 1 | ReminderSettingsUnitOfWork.save_reminder_settings | CONTRACT_EXISTS |
| `set_reminder_interval_hours` | reminders | 1 | ReminderSettingsUnitOfWork.save_reminder_settings | CONTRACT_EXISTS |
| `set_reminder_timezone` | reminders | 1 | ReminderSettingsUnitOfWork.save_reminder_settings | CONTRACT_EXISTS |
| `reschedule_task` | reschedule_plan_task | 1 | ProductRepository ProductUnitOfWork.reschedule_task | CONTRACT_EXISTS |
| `get_archived_open_tasks` | show_archived_plan_tasks | 1 | ProductPlanUnitOfWork.get_archived_open_tasks | CONTRACT_EXISTS |
| `get_plan_history` | show_plan_history | 1 | ProductPlanUnitOfWork.get_plan_history | CONTRACT_EXISTS |
| `get_plan_adherence` | show_progress | 1 | ProductPlanUnitOfWork.get_plan_adherence | CONTRACT_EXISTS |
| `get_repeatedly_rescheduled_tasks` | show_progress | 1 | ProductPlanUnitOfWork.get_repeatedly_rescheduled_tasks | CONTRACT_EXISTS |
| `get_task_schedule_history` | show_task_schedule_history | 1 | ProductRepository ProductUnitOfWork.list_task_schedule_events | CONTRACT_EXISTS |
| `add_plan_tasks` | successful_payment | 1 | ProductCoordinator + ProductUnitOfWork.create revision/link/tasks receipt | PARTIAL_CONTRACT |
| `get_expense_breakdown` | view_expense_analysis | 1 | ExpenseBreakdownUnitOfWork.get_expense_breakdown | CONTRACT_EXISTS |

### MIXED

| Legacy API | Вызов(ы) из G54 | Число вызовов | Целевой контракт | Статус |
|---|---|---:|---|---|
| `delete_account_data` | confirm_delete_me | 1 | LifecycleCloseCoordinator + deletion ledger + PaymentRepository boundary | MISSING |
| `revoke_privacy_consent` | confirm_privacy_revoke | 1 | LifecycleCloseCoordinator + ConsentRepository + Product/AI cleanup | MISSING |
| `list_pending_ai_requests` | admin_ai_requests_pending | 1 | AIRequestCoordinator/AIRequestRepository recovery scan | MISSING |
| `claim_ai_request_reconciliation` | admin_confirm_ai_request_review | 1 | AIRequestCoordinator + AIAccountingRepository + ExternalOperationRepository | MISSING |
| `reconcile_ai_request` | admin_confirm_ai_request_review | 1 | AIAccountingRepository.reconcile_unknown / AI request reconciliation | MISSING |
| `prepare_ai_request_reconciliation` | admin_prepare_ai_request_review | 1 | AIRequestCoordinator.prepare_reconciliation | MISSING |
| `begin_ai_request` | ask_ai | 1 | AIRequestCoordinator.prepare_and_reserve | MISSING |
| `settle_ai_request_by_id` | ask_ai | 1 | AIAccountingRepository.settle_request + external operation finish | MISSING |

### PAYMENT

| Legacy API | Вызов(ы) из G54 | Число вызовов | Целевой контракт | Статус |
|---|---|---:|---|---|
| `get_subscription_for_cancellation` | confirm_delete_me, _buy, cancel_subscription | 3 | PaymentRepository PaymentUnitOfWork.get_subscription_for_cancellation | MISSING |
| `mark_subscription_cancelled` | confirm_delete_me, admin_refund, cancel_subscription | 3 | PaymentRepository.sync exact subscription/chain cancellation | MISSING |
| `get_subscription` | p_stability, _buy, _require_paid_followup, ask_ai, cancel_subscription, plans, reminder_worker | 8 | PaymentRepository PaymentUnitOfWork.get_subscription | MISSING |
| `create_payment_intent` | _buy | 1 | PaymentRepository.create_payment_intent | MISSING |
| `has_unresolved_payment_activity` | _buy | 1 | PaymentRepository.list_unresolved_operations | MISSING |
| `mark_payment_intent_failed` | _buy | 1 | PaymentRepository.mark_payment_intent_failed | MISSING |
| `get_payment_intent` | _scan_multiple_paid_invoice_payloads, _scan_unrecorded_paid_invoices, successful_payment, validate_pre_checkout | 4 | PaymentRepository.get_payment_intent | MISSING |
| `get_payment_by_charge_id` | _scan_unrecorded_paid_invoices, admin_confirm_payment_recovery, admin_prepare_payment_recovery, admin_refund | 5 | PaymentRepository.get_payment_by_charge_id | MISSING |
| `list_chain_cancel_confirmations` | admin_chain_cancel_pending, admin_reconcile_chain_cancellation | 2 | PaymentRepository.list_chain_cancel_confirmations | MISSING |
| `claim_chain_cancel_confirmation` | admin_confirm_chain_cancellation | 1 | PaymentRepository.claim_chain_cancel_confirmation | MISSING |
| `finish_chain_cancel_confirmation` | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | 4 | PaymentRepository.finish_chain_cancel_confirmation | MISSING |
| `get_telegram_subscription_chain` | admin_confirm_chain_cancellation, admin_prepare_chain_cancellation, admin_reconcile_chain_cancellation | 3 | PaymentRepository.get_subscription_chain | MISSING |
| `mark_telegram_subscription_chain_cancelled` | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | 2 | PaymentRepository.mark_chain_cancelled | MISSING |
| `claim_payment_recovery_confirmation` | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | 2 | PaymentRepository.claim_recovery_confirmation | MISSING |
| `get_telegram_payment_event` | admin_confirm_payment_recovery, admin_payment_event_review, admin_prepare_payment_recovery | 3 | PaymentRepository.get_payment_event | MISSING |
| `recover_confirmed_first_payment` | admin_confirm_payment_recovery | 1 | PaymentRepository.recover_confirmed_first_payment | MISSING |
| `release_payment_recovery_confirmation` | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | 2 | PaymentRepository.release_recovery_confirmation | MISSING |
| `recover_confirmed_renewal_payment` | admin_confirm_payment_renewal_recovery | 1 | PaymentRepository.recover_confirmed_renewal_payment | MISSING |
| `mark_telegram_payment_event_review` | admin_payment_event_review, successful_payment | 4 | PaymentRepository.mark_payment_event_review | MISSING |
| `record_confirmed_payment_for_review` | admin_payment_event_review, successful_payment | 3 | PaymentRepository.record_confirmed_payment_for_review | MISSING |
| `list_pending_telegram_payment_events` | admin_payment_events | 1 | PaymentRepository.list_pending_payment_events | MISSING |
| `list_payment_recovery_confirmations` | admin_payment_recovery_pending | 1 | PaymentRepository.list_recovery_confirmations | MISSING |
| `list_confirmed_payment_reviews` | admin_payment_review | 1 | PaymentRepository.list_confirmed_payment_reviews | MISSING |
| `prepare_chain_cancel_confirmation` | admin_prepare_chain_cancellation | 1 | PaymentRepository.prepare_chain_cancel_confirmation | MISSING |
| `prepare_payment_recovery_confirmation` | admin_prepare_payment_recovery | 1 | PaymentRepository.prepare_payment_recovery_confirmation | MISSING |
| `prepare_payment_renewal_recovery_confirmation` | admin_prepare_payment_renewal_recovery | 1 | PaymentRepository.prepare_renewal_recovery_confirmation | MISSING |
| `reconcile_payment_event_as_processed` | admin_reconcile_payment_event | 1 | PaymentRepository.reconcile_payment_event_as_processed | MISSING |
| `mark_payment_refund_pending` | admin_refund | 1 | PaymentRepository.mark_refund_pending | MISSING |
| `mark_payment_refunded` | admin_refund | 3 | PaymentRepository.mark_refunded | MISSING |
| `record_orphan_star_payment_for_refund` | admin_refund | 1 | PaymentRepository.record_orphan_payment_for_review | MISSING |
| `list_telegram_subscription_chains` | admin_subscription_chains | 1 | PaymentRepository.list_subscription_chains | MISSING |
| `sync_subscription_auto_renew` | subscription_updated | 1 | PaymentRepository.sync_subscription_auto_renew | MISSING |
| `activate_subscription` | successful_payment | 1 | PaymentRepository.activate_subscription (atomic local Payment UoW) | MISSING |
| `get_telegram_payment_event_status` | successful_payment | 1 | PaymentRepository.get_payment_event_status | MISSING |
| `mark_telegram_payment_event_processed` | successful_payment | 1 | PaymentRepository.mark_payment_event_processed | MISSING |
| `record_telegram_payment_event` | successful_payment | 1 | PaymentRepository.record_payment_event (durable inbox) | MISSING |
| `claim_payment_intent_for_checkout` | validate_pre_checkout | 1 | PaymentRepository.claim_payment_intent_for_checkout | MISSING |
| `init_commercial_db` | main | 1 | S0 migration runner; runtime must call readiness only | MISSING |

### OPERATIONAL

| Legacy API | Вызов(ы) из G54 | Число вызовов | Целевой контракт | Статус |
|---|---|---:|---|---|
| `get_operational_queue_summary` | admin_ops_status | 1 | OperationalReadModel.query_summary | PARTIAL_CONTRACT |
| `utc_now` | admin_ops_status, ask_ai, carry_archived_task, show_plan_calendar | 4 | Clock.now (injected) | MISSING |
| `init_db` | main | 1 | S0 startup_readiness.assert_runtime_ready; explicit migration runner | MISSING |

## 4. Что показывает матрица

### 4.1 PRODUCT

Core Product UoW покрывает базовые profile/progress/snapshot/task operations. Plan, expense breakdown и reminder settings имеют отдельные Protocols. Но:
- `add_plan_tasks` требует command/receipt API, чтобы повторный запуск после оплаты/сбоя не дублировал задачи;
- reminder queue primitives не заменяют coordinator и durable occurrence materialization;
- прямые legacy reminder due/advance calls не считаются закрытыми только потому, что ReminderQueueRepository уже описан;
- cleanup/retention должен быть generation-scoped и fenced.

### 4.2 CONSENT_EVIDENCE

Все consent APIs требуют отдельного ConsentRepository и explicit evidence model. Текущие generation/product Protocols не заменяют consent evidence store. AI consent revoke должен сериализоваться с AI request lifecycle; terms acceptance и primary privacy consent имеют разные policy versions/uses.

### 4.3 MIXED

Оба destructive lifecycle handlers и AI accounting/reconciliation calls требуют coordinators:
- `revoke_privacy_consent` / `delete_account_data` — OPS1-F/C1 + OPS1-C;
- `begin_ai_request` / `settle_ai_request_by_id` / reconciliation — G42/G44 AI lifecycle, global accounting, external operation journal.
Их нельзя переносить как последовательные вызовы независимых storage APIs без общей transaction/fence схемы.

### 4.4 PAYMENT

В G54 зарегистрировано 65 rows / 74 calls. Все перечисленные legacy payment APIs должны перейти в отдельный PaymentRepository/PaymentCoordinator. Нельзя просто переименовать функции commercial_storage: контракт должен сохранить точные charge/user/payload/currency/amount checks, durable inbox, chain consistency, refund/cancel reconciliation и независимость от generation_id.

### 4.5 OPERATIONAL

- `get_operational_queue_summary` — read model, собирающий агрегаты PAY1/AI1; не write UoW.
- `utc_now` — injected Clock port для детерминированных тестов и согласованной lease logic.
- `init_db` / `init_commercial_db` — schema mutators должны быть вынесены из runtime startup; runtime вызывает read-only readiness, миграции — только explicit runner.

## 5. Приоритеты по закрытию

| Приоритет | Контракт/работа | Закрывает |
|---|---|---|
| P0 | S0 readiness/migration runner | OPERATIONAL initializer calls |
| P0 | Shared OPS1-F lifecycle mutex + C1 ConsentRepository | PRODUCT/AI/revoke/delete fencing |
| P0 | PaymentRepository + PaymentCoordinator | все PAYMENT rows/calls |
| P0 | AIAccountingRepository + G44 AIRequestCoordinator | MIXED AI request/reconciliation calls |
| P1 | Product core/plan/expense UoW adapters + receipts | PRODUCT CRUD/plan flows |
| P1 | Reminder occurrence coordinator/queue/delivery | reminder due/advance/is_due calls |
| P1 | Operational read model + Clock | operational read/time APIs |
| P2 | Caller-by-caller conversion and zero legacy call proof | all 140 rows / 156 calls |

## 6. Обязательное доказательство закрытия одной caller row

Для каждой исходной строки G54 нужно сохранить:
1. exact source file/blob SHA, function and callsite;
2. target coordinator/repository method and immutable context source;
3. owner key and bounded-context classification;
4. transaction/UoW boundary and shared-lock requirement;
5. exact rowcount/CAS/idempotency receipt where writes occur;
6. external operation intent/UNKNOWN/reconciliation where side effects occur;
7. final delivery fence for data-bearing Telegram messages;
8. backend parity test references (SQLite and PostgreSQL);
9. runtime evidence in isolated environment after authorization;
10. reviewer/owner approval for the cutover gate.

Одна изменённая функция не закрывает caller row, если в ней остались обходные вызовы, helper indirection или data-bearing response без fence.

## 7. Что нельзя считать закрытием

- наличие Protocol method без concrete adapter;
- наличие fake без backend parity tests;
- успешная компиляция без transaction/concurrency tests;
- перевод handler на новый API при сохранении старого storage fallback;
- изменение G54 статуса вручную без source/runtime evidence;
- один общий UoW, который удерживает SQL transaction во время Telegram/AI network call;
- payment rows, помеченные generation_id без отдельного owner approval.

## 8. Owner permissions

G90 не требует разрешения владельца: это статическая трассировка существующих API и подготовка очередности.

Отдельное согласование потребуется до:
- утверждения G34 и D-01–D-10;
- фиксации consent, key custody, retention/deletion ledger policy;
- выбора Payment/AI accounting policies;
- изменения runtime code, схемы или migration path;
- DB connection/DDL/DML, Neon/Infrlo changes;
- tests/Actions where existing restrictions apply;
- deployment/restart/merge/PR workflow.

Когда следующий шаг упрётся в один из этих gates, работа остановится на этом шаге и владельцу будет направлен конкретный запрос: что меняется, зачем, где, риск и безопасная альтернатива.

## 9. Итог

G90 связывает все 140 G54 caller rows / 156 calls с целевыми contracts и показывает, что основная незакрытая масса сосредоточена в отдельных PAYMENT и CONSENT/AI contexts, а не только в ProductRepository. Следующий технический этап — определить shared transaction composition contract и точные DTO/UoW boundaries для OPS1-F, PAY1 и AI1 до написания DB adapters.

**Release remains NO-GO.** G90 не изменяет runtime и не подтверждает закрытие ни одной caller row.


## 10. Уточнение полноты G54 API mapping

При автоматической сверке всех уникальных пар (classification, api) обнаружен один пропущенный API в первой версии таблицы: `has_ai_consent` (CONSENT_EVIDENCE). Он относится к `AIConsentRepository.get_current_ai_consent` / consent evidence projection. Отдельный AI consent evidence contract пока отсутствует, поэтому статус **MISSING**. Этот API входит в исходные 18 CONSENT_EVIDENCE rows / 19 calls и не меняет контрольные итоги G54. Полный набор G54 API теперь представлен в матрице: 90 уникальных API names; повторяющиеся APIs в разных caller rows агрегированы с сохранением общего count и списка callers.
