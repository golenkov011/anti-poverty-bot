# G81 — reconciled G54 caller inventory and zero-legacy-call acceptance

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статическая сверка caller manifest и source blobs; не является разрешением на перенос, изменение БД или cutover.

## 1. Источник истины и арифметическая сверка

- G54 JSON: `docs/generation-g54-caller-context-propagation-matrix.json`
- G54 blob SHA: `a3d3d098596e01ec71d072239bd4268b3213db2f`
- Manifest version: 1
- Declared source ref: `integration/final-diagnostic-polling-postgres-2026-12-21`

| Класс | Строк в G54 | Вызовов | Фактическая сверка |
|---|---:|---:|---|
| CONSENT_EVIDENCE | 18 | 19 | совпадает |
| PRODUCT | 43 | 49 | совпадает |
| PAYMENT | 65 | 74 | совпадает |
| MIXED | 8 | 8 | совпадает |
| OPERATIONAL | 6 | 6 | совпадает |
| **Итого** | **140** | **156** | **совпадает** |

## 2. Проверка актуальности source blobs

| Файл | SHA в G54 | Текущий SHA | Результат |
|---|---|---|---|
| bot.py | `e1e035661546697cdfb589c70104fbf21d64ebe9` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | совпадает |
| commercial.py | `09f496b1bf98b6ab05451ef1773a2513f8d98253` | `09f496b1bf98b6ab05451ef1773a2513f8d98253` | совпадает |
| main.py | `64856fc238d3542f00304d78e63886ea6d90741c` | `64856fc238d3542f00304d78e63886ea6d90741c` | совпадает |

## 3. Сводка по целевым bounded contexts

| Класс G54 | Строки / вызовы | Целевой владелец | Статус переноса |
|---|---:|---|---|
| CONSENT_EVIDENCE | 18 / 19 | ConsentRepository / ConsentGenerationCoordinator (C1) | OPEN — все исходные строки требуют отдельного доказательства |
| PRODUCT | 43 / 49 | ProductRepository / ProductPlanRepository / ExpenseBreakdownRepository / ReminderSettingsRepository (P1/P2) | OPEN — все исходные строки требуют отдельного доказательства |
| PAYMENT | 65 / 74 | PaymentRepository / PaymentEventRepository / PaymentOperationCoordinator (PAY1; PaymentContext, без generation_id) | OPEN — все исходные строки требуют отдельного доказательства |
| MIXED | 8 / 8 | Quarantine pending split: AI1 + OPS1-C + PAYMENT boundary; no direct migration as one API | OPEN — все исходные строки требуют отдельного доказательства |
| OPERATIONAL | 6 / 6 | OperationalRepository / StartupReadinessCoordinator (S0/OPS1) | OPEN — все исходные строки требуют отдельного доказательства |

Важно: классификация PAYMENT не означает, что все операции можно механически переносить в один модуль. Telegram API операции, inbox events, entitlement projections, refunds и reconciliation должны сохранять раздельные транзакционные границы. MIXED запрещён к прямому переносу как единый API.

## 4. Полный API-to-caller реестр, сгруппированный без потери row_id

### CONSENT_EVIDENCE

Целевой владелец: ConsentRepository / ConsentGenerationCoordinator (C1).

| Source | API | Callers | G54 row_id | Строк / вызовов | Tables |
|---|---|---|---|---:|---|
| bot.py | `accept_privacy_consent` | cmd_accept_privacy | `G12-001` | 1 / 1 | privacy_acceptances |
| bot.py | `has_privacy_consent` | cmd_financial_history, cmd_last_result, cmd_start, require_current_privacy_consent, start_diag | `G12-004`, `G12-006`, `G12-008`, `G12-017`, `G12-019` | 5 / 5 | privacy_acceptances |
| commercial.py | `accept_terms` | accept_terms_callback | `G12-033` | 1 / 1 | terms_acceptances |
| commercial.py | `has_accepted_terms` | _buy, validate_pre_checkout | `G12-023`, `G12-137` | 2 / 2 | terms_acceptances |
| commercial.py | `has_ai_consent` | ask_ai | `G12-082` | 1 / 1 | ai_consents |
| commercial.py | `has_privacy_consent` | _require_debt_plan_access, _require_expense_privacy_consent, _require_savings_plan_access, ai_consent, ask_ai, reminder_worker | `G12-026`, `G12-027`, `G12-029`, `G12-076`, `G12-083`, `G12-104` | 6 / 7 | privacy_acceptances |
| commercial.py | `revoke_ai_consent` | ai_revoke | `G12-078` | 1 / 1 | ai_consents |
| commercial.py | `set_ai_consent` | ai_consent | `G12-077` | 1 / 1 | ai_consents |

### PRODUCT

Целевой владелец: ProductRepository / ProductPlanRepository / ExpenseBreakdownRepository / ReminderSettingsRepository (P1/P2).

| Source | API | Callers | G54 row_id | Строк / вызовов | Tables |
|---|---|---|---|---:|---|
| bot.py | `delete_progress` | cmd_cancel | `G12-002` | 1 / 1 | diagnostic_progress |
| bot.py | `finalize_diagnostic` | p_stability | `G12-013` | 1 / 1 | diagnostic_progress, user_answers, financial_snapshots, action_tasks, task_reminders, action_plan_revisions, plan_diagnostic_links |
| bot.py | `get_financial_snapshots` | cmd_financial_history, p_stability | `G12-003`, `G12-014` | 2 / 2 | financial_snapshots |
| bot.py | `get_progress` | start_diag | `G12-018` | 1 / 1 | diagnostic_progress |
| bot.py | `get_user` | cmd_last_result | `G12-005` | 1 / 1 | user_answers |
| bot.py | `list_tasks` | cmd_last_result | `G12-007` | 1 / 1 | action_tasks |
| bot.py | `save_progress` | persist_progress | `G12-016` | 1 / 1 | diagnostic_progress |
| commercial.py | `add_plan_tasks` | successful_payment | `G12-127` | 1 / 1 | action_tasks, task_reminders, action_plan_revisions |
| commercial.py | `advance_reminder` | reminder_worker | `G12-098` | 1 / 2 | user_reminders |
| commercial.py | `advance_task_reminder` | reminder_worker | `G12-099` | 1 / 2 | user_reminders, task_reminders, action_tasks |
| commercial.py | `carry_forward_archived_task` | carry_archived_task | `G12-089` | 1 / 1 | action_tasks, task_reminders |
| commercial.py | `cleanup_expired_expense_breakdowns` | reminder_worker | `G12-100` | 1 / 1 | expense_breakdowns |
| commercial.py | `complete_task` | mark_task_done | `G12-093` | 1 / 1 | action_tasks, task_reminders |
| commercial.py | `delete_expense_breakdown` | delete_saved_expense_analysis | `G12-091` | 1 / 1 | expense_breakdowns |
| commercial.py | `get_archived_open_tasks` | show_archived_plan_tasks | `G12-114` | 1 / 1 | action_tasks |
| commercial.py | `get_due_reminders` | reminder_worker | `G12-101` | 1 / 1 | user_reminders |
| commercial.py | `get_due_task_reminders` | reminder_worker | `G12-102` | 1 / 1 | task_reminders, action_tasks, user_reminders |
| commercial.py | `get_expense_breakdown` | view_expense_analysis | `G12-138` | 1 / 1 | expense_breakdowns |
| commercial.py | `get_financial_snapshots` | show_progress | `G12-120` | 1 / 1 | financial_snapshots |
| commercial.py | `get_plan_adherence` | show_progress | `G12-121` | 1 / 1 | action_tasks |
| commercial.py | `get_plan_calendar` | mark_task_done, show_plan_calendar | `G12-094`, `G12-116` | 2 / 2 | action_tasks |
| commercial.py | `get_plan_history` | show_plan_history | `G12-119` | 1 / 1 | action_tasks, action_plan_revisions, plan_diagnostic_links |
| commercial.py | `get_reminder_settings` | reminders | `G12-108` | 1 / 2 | user_reminders |
| commercial.py | `get_repeatedly_rescheduled_tasks` | show_progress | `G12-122` | 1 / 1 | action_tasks, task_schedule_events |
| commercial.py | `get_task_schedule_history` | show_task_schedule_history | `G12-124` | 1 / 1 | action_tasks, task_schedule_events |
| commercial.py | `get_user` | ask_ai, successful_payment | `G12-081`, `G12-130` | 2 / 2 | user_answers |
| commercial.py | `is_reminder_due` | reminder_worker | `G12-105` | 1 / 1 | user_reminders |
| commercial.py | `is_task_reminder_due` | reminder_worker | `G12-106` | 1 / 1 | task_reminders, action_tasks, user_reminders |
| commercial.py | `list_tasks` | show_plan | `G12-115` | 1 / 1 | action_tasks |
| commercial.py | `rebalance_overdue_tasks` | mark_task_done, show_plan_calendar | `G12-095`, `G12-117` | 2 / 2 |  |
| commercial.py | `reschedule_task` | reschedule_plan_task | `G12-113` | 1 / 1 | action_tasks, task_schedule_events, task_reminders |
| commercial.py | `save_expense_breakdown` | finish_expense_analysis | `G12-092` | 1 / 1 | expense_breakdowns |
| commercial.py | `set_reminder_daily_time` | reminders | `G12-109` | 1 / 1 | user_reminders |
| commercial.py | `set_reminder_interval_hours` | reminders | `G12-110` | 1 / 1 | user_reminders, task_reminders, action_tasks |
| commercial.py | `set_reminder_timezone` | reminders | `G12-111` | 1 / 1 | user_reminders |
| commercial.py | `set_reminders` | reminder_worker, reminders | `G12-107`, `G12-112` | 2 / 5 | user_reminders |
| commercial.py | `task_progress` | mark_task_done, show_progress | `G12-096`, `G12-123` | 2 / 2 | action_tasks |

### PAYMENT

Целевой владелец: PaymentRepository / PaymentEventRepository / PaymentOperationCoordinator (PAY1; PaymentContext, без generation_id).

| Source | API | Callers | G54 row_id | Строк / вызовов | Tables |
|---|---|---|---|---:|---|
| bot.py | `get_subscription` | p_stability | `G12-015` | 1 / 1 | subscriptions |
| bot.py | `get_subscription_for_cancellation` | confirm_delete_me | `G12-010` | 1 / 1 | subscriptions |
| bot.py | `mark_subscription_cancelled` | confirm_delete_me | `G12-011` | 1 / 1 | payment_user_locks, telegram_subscription_chains, subscriptions |
| commercial.py | `activate_subscription` | successful_payment | `G12-126` | 1 / 1 | payment_user_locks, payments, payment_intents, subscriptions, telegram_subscription_chains |
| commercial.py | `claim_chain_cancel_confirmation` | admin_confirm_chain_cancellation | `G12-038` | 1 / 1 | subscription_cancel_confirmations |
| commercial.py | `claim_payment_intent_for_checkout` | validate_pre_checkout | `G12-135` | 1 / 1 | payment_user_locks, payment_intents, subscriptions |
| commercial.py | `claim_payment_recovery_confirmation` | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | `G12-042`, `G12-047` | 2 / 2 | payment_recovery_confirmations |
| commercial.py | `create_payment_intent` | _buy | `G12-020` | 1 / 1 | payment_user_locks, payment_intents |
| commercial.py | `finish_chain_cancel_confirmation` | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | `G12-039`, `G12-065` | 2 / 4 | subscription_cancel_confirmations |
| commercial.py | `get_payment_by_charge_id` | _scan_unrecorded_paid_invoices, admin_confirm_payment_recovery, admin_prepare_payment_recovery, admin_refund | `G12-031`, `G12-043`, `G12-061`, `G12-070` | 4 / 5 | payments, subscriptions |
| commercial.py | `get_payment_intent` | _scan_multiple_paid_invoice_payloads, _scan_unrecorded_paid_invoices, successful_payment, validate_pre_checkout | `G12-030`, `G12-032`, `G12-128`, `G12-136` | 4 / 4 | payment_intents |
| commercial.py | `get_subscription` | _buy, _require_paid_followup, ask_ai, cancel_subscription, plans, reminder_worker | `G12-021`, `G12-028`, `G12-080`, `G12-086`, `G12-097`, `G12-103` | 6 / 7 | subscriptions |
| commercial.py | `get_subscription_for_cancellation` | _buy, cancel_subscription | `G12-022`, `G12-087` | 2 / 2 | subscriptions |
| commercial.py | `get_telegram_payment_event` | admin_confirm_payment_recovery, admin_payment_event_review, admin_prepare_payment_recovery | `G12-044`, `G12-052`, `G12-062` | 3 / 3 | telegram_payment_events |
| commercial.py | `get_telegram_payment_event_status` | successful_payment | `G12-129` | 1 / 1 | telegram_payment_events |
| commercial.py | `get_telegram_subscription_chain` | admin_confirm_chain_cancellation, admin_prepare_chain_cancellation, admin_reconcile_chain_cancellation | `G12-040`, `G12-059`, `G12-066` | 3 / 3 | telegram_subscription_chains |
| commercial.py | `has_unresolved_payment_activity` | _buy | `G12-024` | 1 / 1 | confirmed_payment_reviews, telegram_payment_events, payments |
| commercial.py | `list_chain_cancel_confirmations` | admin_chain_cancel_pending, admin_reconcile_chain_cancellation | `G12-035`, `G12-067` | 2 / 2 | subscription_cancel_confirmations |
| commercial.py | `list_confirmed_payment_reviews` | admin_payment_review | `G12-057` | 1 / 1 | confirmed_payment_reviews |
| commercial.py | `list_payment_recovery_confirmations` | admin_payment_recovery_pending | `G12-056` | 1 / 1 | payment_recovery_confirmations |
| commercial.py | `list_pending_telegram_payment_events` | admin_payment_events | `G12-055` | 1 / 1 | telegram_payment_events |
| commercial.py | `list_telegram_subscription_chains` | admin_subscription_chains | `G12-075` | 1 / 1 | telegram_subscription_chains |
| commercial.py | `mark_payment_intent_failed` | _buy | `G12-025` | 1 / 1 | payment_intents |
| commercial.py | `mark_payment_refund_pending` | admin_refund | `G12-071` | 1 / 1 | payments, payment_user_locks |
| commercial.py | `mark_payment_refunded` | admin_refund | `G12-072` | 1 / 3 | payments, payment_user_locks, confirmed_payment_reviews, telegram_payment_events, subscriptions, telegram_subscription_chains |
| commercial.py | `mark_subscription_cancelled` | admin_refund, cancel_subscription | `G12-073`, `G12-088` | 2 / 2 | payment_user_locks, telegram_subscription_chains, subscriptions |
| commercial.py | `mark_telegram_payment_event_processed` | successful_payment | `G12-131` | 1 / 1 | telegram_payment_events |
| commercial.py | `mark_telegram_payment_event_review` | admin_payment_event_review, successful_payment | `G12-053`, `G12-132` | 2 / 4 | telegram_payment_events |
| commercial.py | `mark_telegram_subscription_chain_cancelled` | admin_confirm_chain_cancellation, admin_reconcile_chain_cancellation | `G12-041`, `G12-068` | 2 / 2 | subscriptions, telegram_subscription_chains |
| commercial.py | `prepare_chain_cancel_confirmation` | admin_prepare_chain_cancellation | `G12-060` | 1 / 1 | telegram_subscription_chains, subscription_cancel_confirmations |
| commercial.py | `prepare_payment_recovery_confirmation` | admin_prepare_payment_recovery | `G12-063` | 1 / 1 | payments, subscriptions, telegram_subscription_chains, payment_recovery_confirmations, confirmed_payment_reviews |
| commercial.py | `prepare_payment_renewal_recovery_confirmation` | admin_prepare_payment_renewal_recovery | `G12-064` | 1 / 1 | payment_recovery_confirmations, confirmed_payment_reviews |
| commercial.py | `reconcile_payment_event_as_processed` | admin_reconcile_payment_event | `G12-069` | 1 / 1 | telegram_payment_events, payment_user_locks, payments, subscriptions, telegram_subscription_chains, confirmed_payment_reviews |
| commercial.py | `record_confirmed_payment_for_review` | admin_payment_event_review, successful_payment | `G12-054`, `G12-133` | 2 / 3 | payment_user_locks, confirmed_payment_reviews, payment_intents, telegram_subscription_chains, payments |
| commercial.py | `record_orphan_star_payment_for_refund` | admin_refund | `G12-074` | 1 / 1 | payment_user_locks, payments |
| commercial.py | `record_telegram_payment_event` | successful_payment | `G12-134` | 1 / 1 | telegram_payment_events |
| commercial.py | `recover_confirmed_first_payment` | admin_confirm_payment_recovery | `G12-045` | 1 / 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, payments, payment_intents, confirmed_payment_reviews, telegram_payment_events |
| commercial.py | `recover_confirmed_renewal_payment` | admin_confirm_payment_renewal_recovery | `G12-048` | 1 / 1 | payment_recovery_confirmations, payment_user_locks, subscriptions, telegram_subscription_chains, confirmed_payment_reviews, telegram_payment_events |
| commercial.py | `release_payment_recovery_confirmation` | admin_confirm_payment_recovery, admin_confirm_payment_renewal_recovery | `G12-046`, `G12-049` | 2 / 2 | payment_recovery_confirmations, confirmed_payment_reviews |
| commercial.py | `sync_subscription_auto_renew` | subscription_updated | `G12-125` | 1 / 1 | payment_user_locks, subscriptions, payments, telegram_subscription_chains |
| main.py | `init_commercial_db` | main | `G12-139` | 1 / 1 | task_reminders, action_tasks, user_reminders, payment_recovery_confirmations, payment_intents, subscriptions, payments, ai_usage |

### MIXED

Целевой владелец: Quarantine pending split: AI1 + OPS1-C + PAYMENT boundary; no direct migration as one API.

| Source | API | Callers | G54 row_id | Строк / вызовов | Tables |
|---|---|---|---|---:|---|
| bot.py | `delete_account_data` | confirm_delete_me | `G12-009` | 1 / 1 | ai_request_reconciliation_confirmations, ai_requests, subscriptions |
| bot.py | `revoke_privacy_consent` | confirm_privacy_revoke | `G12-012` | 1 / 1 | ai_request_reconciliation_confirmations, ai_requests |
| commercial.py | `begin_ai_request` | ask_ai | `G12-079` | 1 / 1 | ai_usage, ai_requests |
| commercial.py | `claim_ai_request_reconciliation` | admin_confirm_ai_request_review | `G12-036` | 1 / 1 | ai_request_reconciliation_confirmations |
| commercial.py | `list_pending_ai_requests` | admin_ai_requests_pending | `G12-034` | 1 / 1 | ai_requests |
| commercial.py | `prepare_ai_request_reconciliation` | admin_prepare_ai_request_review | `G12-058` | 1 / 1 | ai_requests, ai_request_reconciliation_confirmations |
| commercial.py | `reconcile_ai_request` | admin_confirm_ai_request_review | `G12-037` | 1 / 1 | ai_request_reconciliation_confirmations, ai_requests, ai_usage |
| commercial.py | `settle_ai_request_by_id` | ask_ai | `G12-084` | 1 / 1 |  |

### OPERATIONAL

Целевой владелец: OperationalRepository / StartupReadinessCoordinator (S0/OPS1).

| Source | API | Callers | G54 row_id | Строк / вызовов | Tables |
|---|---|---|---|---:|---|
| commercial.py | `get_operational_queue_summary` | admin_ops_status | `G12-050` | 1 / 1 |  |
| commercial.py | `utc_now` | admin_ops_status, ask_ai, carry_archived_task, show_plan_calendar | `G12-051`, `G12-085`, `G12-090`, `G12-118` | 4 / 4 |  |
| main.py | `init_db` | main | `G12-140` | 1 / 1 |  |

## 5. Особые смешанные операции — обязательное разложение

| API | Caller | G54 row_id | Почему нельзя переносить целиком | Целевое разложение |
|---|---|---|---|---|
| `delete_account_data` | confirm_delete_me | `G12-009` | Смешивает пользовательские данные и/или независимый платёжный/AI контекст; нужен отдельный lifecycle journal и точная область владения. | OPS1-C coordinator + специализированные C1/P1/PAY1/AI1 repositories; сохранить payment evidence по D-01/D-09/D-10. |
| `revoke_privacy_consent` | confirm_privacy_revoke | `G12-012` | Смешивает пользовательские данные и/или независимый платёжный/AI контекст; нужен отдельный lifecycle journal и точная область владения. | OPS1-C coordinator + специализированные C1/P1/PAY1/AI1 repositories; сохранить payment evidence по D-01/D-09/D-10. |
| `begin_ai_request` | ask_ai | `G12-079` | AI quota, provider spend, request lifecycle и external side effect нельзя считать одной удаляемой пользовательской записью. | AIRequestCoordinator + generation quota + global provider accounting + ExternalOperationRepository; revoke/delete сериализуются через OPS1-F. |
| `claim_ai_request_reconciliation` | admin_confirm_ai_request_review | `G12-036` | AI quota, provider spend, request lifecycle и external side effect нельзя считать одной удаляемой пользовательской записью. | AIRequestCoordinator + generation quota + global provider accounting + ExternalOperationRepository; revoke/delete сериализуются через OPS1-F. |
| `list_pending_ai_requests` | admin_ai_requests_pending | `G12-034` | AI quota, provider spend, request lifecycle и external side effect нельзя считать одной удаляемой пользовательской записью. | AIRequestCoordinator + generation quota + global provider accounting + ExternalOperationRepository; revoke/delete сериализуются через OPS1-F. |
| `prepare_ai_request_reconciliation` | admin_prepare_ai_request_review | `G12-058` | AI quota, provider spend, request lifecycle и external side effect нельзя считать одной удаляемой пользовательской записью. | AIRequestCoordinator + generation quota + global provider accounting + ExternalOperationRepository; revoke/delete сериализуются через OPS1-F. |
| `reconcile_ai_request` | admin_confirm_ai_request_review | `G12-037` | AI quota, provider spend, request lifecycle и external side effect нельзя считать одной удаляемой пользовательской записью. | AIRequestCoordinator + generation quota + global provider accounting + ExternalOperationRepository; revoke/delete сериализуются через OPS1-F. |
| `settle_ai_request_by_id` | ask_ai | `G12-084` | AI quota, provider spend, request lifecycle и external side effect нельзя считать одной удаляемой пользовательской записью. | AIRequestCoordinator + generation quota + global provider accounting + ExternalOperationRepository; revoke/delete сериализуются через OPS1-F. |

## 6. Правила закрытия каждой исходной строки

Ни одна строка G54 не считается закрытой только потому, что новый Protocol или adapter существует. Для каждого row_id обязательны:

1. **Caller proof:** exact source line/function and new call path on the same reviewed commit.
2. **Context capture:** immutable context captured once at scenario entry; PAYMENT uses PaymentContext and explicitly no generation_id; consent follows approved D-03 semantics.
3. **Propagation proof:** context reaches repository/UoW unchanged; all joins, UPSERT, deletes and reads include the correct owner key.
4. **Transaction proof:** correct bounded-context transaction, lock order, CAS/rowcount and rollback behavior.
5. **Side-effect proof:** provider/Telegram operation has stable operation identity, lease/fencing and UNKNOWN reconciliation where applicable.
6. **Delivery proof:** final consent/generation/entitlement fence before any data-bearing Telegram response or external send.
7. **Backend parity:** identical contract outcomes on SQLite and PostgreSQL.
8. **Regression evidence:** authorized tests cover success, retry, race, timeout, rollback, restore and cross-owner isolation.
9. **Manifest closure:** row status updated with evidence refs; source hashes and row/call counts regenerated.

## 7. Measurable zero-legacy-call gate

Cutover cannot be declared until all of these conditions hold:

- G54 rows: 140/140 have status CLOSED with exact evidence references; no NOT_CLOSED/REVIEW_REQUIRED/UNVERIFIED remain.
- Direct calls: all 156 calls are either routed through approved context-aware repositories/coordinators or explicitly excluded by owner-approved classification.
- PRODUCT: zero direct app calls to user_id-only product storage APIs.
- CONSENT_EVIDENCE: zero mutable-projection writes that bypass immutable evidence lifecycle.
- PAYMENT: zero product-generation foreign keys; every mutation has payment-scope lock and exact charge/chain identity where relevant.
- MIXED: zero unreviewed mixed APIs; AI spend/quota/external/lifecycle journals physically and transactionally separated.
- OPERATIONAL: startup/readiness and operational actions have explicit scope and stable operation identity.
- No untracked dynamic imports, indirect storage aliases, SQL helpers or worker callsites outside the regenerated inventory.
- Source manifests are regenerated from exact branch commit; stale source hashes invalidate the evidence.

## 8. Count reconciliation rules

- One G54 row may represent multiple direct calls (`count`); preserve both row_id and count.
- Same API may have several callers and multiple rows; do not collapse caller-level acceptance into a single API-level status.
- API grouping in this document is navigation only; row_id remains the atomic evidence unit.
- Any new caller/API added after the source freeze invalidates the zero-legacy-call gate until added to the manifest.

## 9. Current evidence status and restrictions

- Arithmetic and source-blob freshness checks above are static evidence only.
- G54 itself marks every row `NOT_CLOSED`; entry context is `UNVERIFIED`; immutable propagation is `UNVERIFIED`; final delivery/side-effect fence is `REVIEW_REQUIRED`.
- This work did not modify application code, manifests or runtime behavior.
- No DB connections, catalog/data reads, DDL/DML, migrations, tests, compile checks or GitHub Actions were performed.
- No production, Neon, Infrlo, Telegram, payment provider, AI provider, deployment, secret or PR workflow was touched.
- Old Infrlo SQLite data remains out of migration scope.
- G34 and D-01–D-10 remain OPEN; no owner approval is inferred.
- Release remains NO-GO pending approvals, concrete adapters, authorized isolated evidence, integration/regression tests, legal/payment/security gates and explicit owner Go.

## 10. Next safe package

G82: perform a static callgraph audit for indirect/aliased storage access and dynamic SQL/storage dispatch, then reconcile the result with G54 so the 140/156 manifest is not mistaken for a complete repository-wide call graph. No tests/runtime/DB work until separately authorized.