# G385 — runtime call-site → SQL verb → table → purpose matrix

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `5c9764bb8bdea866445b82d3d3bafce04cd023b9` (G384)  
Тип работы: read-only source audit; без изменения runtime-кода, SQL, схемы и БД.

## 1. Назначение

G384 доказал наличие активных прямых SQL-путей в `commercial_storage.py`. G385 уточняет их по четырём измерениям:
1. runtime caller;
2. SQL verb;
3. затрагиваемая таблица;
4. purpose / actor-класс.

Purpose и actor ниже являются классификацией по вызывающему handler/worker и смыслу операции, а не утверждением о существующей авторизационной роли PostgreSQL. Это ещё не GRANT manifest: точные column-level privileges, транзакционные границы и effective role grants не проверялись.

## 2. Прямые SQL пути и caller mapping

### 2.1. User-facing paths

| Caller в runtime | Функция storage | SQL verb | Таблицы | Purpose / actor |
|---|---|---|---|---|
| `plans`, `_buy`, `_require_paid_followup`, `p_stability` | `get_subscription` | SELECT | `subscriptions` | пользовательский доступ / billing read |
| `_buy`, `cancel_subscription` | `get_subscription_for_cancellation` | SELECT | `subscriptions` | пользовательский запрос отмены |
| `_buy`, `validate_pre_checkout` | `has_accepted_terms` | SELECT | `terms_acceptances` | проверка версии условий до покупки |
| `_require_paid_followup`, `_require_expense_privacy_consent`, `_require_savings_plan_access`, `_require_debt_plan_access`, `require_current_privacy_consent`, `cmd_start`, `start_diag` | `has_privacy_consent` | SELECT | `privacy_acceptances` | privacy/financial-data consent read |
| `accept_terms_callback` | `accept_terms` | INSERT/UPDATE | `terms_acceptances` | явное подтверждение условий пользователем |
| `_scan_unrecorded_paid_invoices`, `_scan_multiple_paid_invoice_payloads` | `get_payment_intent` | SELECT | `payment_intents` | сверка Telegram Stars evidence |
| `_scan_unrecorded_paid_invoices`, `admin_refund`, `admin_prepare_payment_recovery`, `admin_confirm_payment_recovery`, `admin_payment_event_review` | `get_payment_by_charge_id` | SELECT | `payments`, `subscriptions` | платёжная сверка / operator workflows |
| `_buy` | `has_unresolved_payment_activity` | SELECT | `confirmed_payment_reviews`, `telegram_payment_events`, `payments` | fail-closed gate перед новой покупкой |
| `cancel_subscription` | `get_subscription_for_cancellation`, `get_subscription` | SELECT | `subscriptions` | пользовательская отмена подписки |

**Граница:** `has_privacy_consent` остаётся отдельным прямым SELECT, тогда как grant/revoke уже выполняются через lifecycle UOW. Проверка consent не должна считаться эквивалентом fence-first authorization в той же транзакции, где читаются или изменяются финансовые данные.

### 2.2. Reminder worker и housekeeping

| Caller | Функция storage | SQL verb | Таблицы | Purpose / actor |
|---|---|---|---|---|
| `reminder_worker` | `get_due_reminders` | SELECT | `user_reminders` | выбор кандидатов пользовательских напоминаний |
| `reminder_worker` | `is_reminder_due` | SELECT | `user_reminders` | повторная проверка перед отправкой |
| `reminder_worker` | `advance_reminder` | SELECT/UPDATE | `user_reminders` | перенос следующего срока |
| `reminder_worker` | `get_due_task_reminder_candidates` | SELECT | `task_reminders`, `action_tasks`, `user_reminders` | выбор задач-кандидатов без чтения текста задачи |
| `reminder_worker` | `advance_task_reminder` | SELECT/UPDATE | `user_reminders`, `task_reminders`, `action_tasks` | планирование следующего уведомления |
| `reminder_worker` | `cleanup_expired_expense_breakdowns` | DELETE | `expense_breakdowns` | housekeeping/удаление истёкших данных |

Отдельные capability/UOW вызовы внутри того же worker: `authorize_paid_followup_delivery`, `get_task_reminder_delivery_snapshot`, `update_reminder_settings_uow`. Наличие этих UOW вызовов не превращает прямые SELECT/UPDATE выше в UOW операции.

**Критический остаток:** durable claim/lease отсутствует. Несколько экземпляров worker потенциально могут одновременно выбрать одну запись; существующая повторная проверка срока не является атомарным claim. Добавление lease потребует отдельного schema approval и тестов многопроцессной конкуренции.

### 2.3. Operator / payment review / recovery

| Caller | Функция storage | SQL verb | Таблицы | Purpose / actor |
|---|---|---|---|---|
| `admin_prepare_chain_cancellation` | `get_telegram_subscription_chain`, `prepare_chain_cancel_confirmation` | SELECT; INSERT/SELECT/UPDATE | `telegram_subscription_chains`, `subscription_cancel_confirmations` | подготовка ручной проверки отмены |
| `admin_confirm_chain_cancellation` | `claim_chain_cancel_confirmation`, `get_telegram_subscription_chain`, `finish_chain_cancel_confirmation` | SELECT/UPDATE; SELECT; DELETE | `subscription_cancel_confirmations`, `telegram_subscription_chains` | подтверждение operator workflow |
| `admin_refund` | `record_orphan_star_payment_for_refund` | INSERT/SELECT/UPDATE | `payment_user_locks`, `payments` | создание refund-only ledger marker по точному Telegram evidence |
| `admin_ops_status` | `get_operational_queue_summary` | SELECT | динамический фиксированный список из 10 таблиц ниже | operator-only агрегат очередей |
| `admin_external_operations_pending` | `list_unresolved_external_operations` | SELECT | `external_operations` | просмотр UNKNOWN/NEEDS_REVIEW операций |
| `admin_ai_requests_pending` | `list_pending_ai_requests` | SELECT | `ai_requests` | просмотр зарезервированных AI запросов |
| `admin_prepare_ai_request_review` | `prepare_ai_request_reconciliation` | SELECT/INSERT/UPDATE | `ai_requests`, `ai_request_reconciliation_confirmations` | подготовка ручной AI reconciliation |
| `admin_confirm_ai_request_review` | `claim_ai_request_reconciliation`, `reconcile_ai_request` | UPDATE; SELECT/UPDATE | `ai_request_reconciliation_confirmations`, `ai_requests`, `ai_usage` | operator confirmation и атомарная reconciliation |
| `admin_payment_review` | `list_confirmed_payment_reviews` | SELECT | `confirmed_payment_reviews` | просмотр payment review queue |
| `admin_payment_recovery_pending` | `list_payment_recovery_confirmations` | SELECT | `payment_recovery_confirmations` | просмотр recovery queue |
| `admin_prepare_payment_recovery` | `get_payment_by_charge_id`, `get_telegram_payment_event`, `prepare_payment_recovery_confirmation` | SELECT; SELECT; SELECT/INSERT/UPDATE | `payments`, `subscriptions`, `telegram_payment_events`, `payment_intents`, `confirmed_payment_reviews`, `payment_recovery_confirmations` | подготовка ручного восстановления первой оплаты |
| `admin_confirm_payment_recovery` | `get_payment_by_charge_id`, `get_telegram_payment_event`, `claim_payment_recovery_confirmation`, `recover_confirmed_first_payment`, `release_payment_recovery_confirmation` | SELECT; SELECT; UPDATE; SELECT/INSERT/UPDATE/DELETE; SELECT/UPDATE | `payments`, `subscriptions`, `telegram_payment_events`, `payment_intents`, `confirmed_payment_reviews`, `payment_recovery_confirmations`, `payment_user_locks`, `telegram_subscription_chains` | ручное восстановление только по подтверждённому evidence |
| `admin_payment_events` | `list_pending_telegram_payment_events` | SELECT | `telegram_payment_events` | просмотр durable payment inbox |
| `admin_payment_event_review` | `get_telegram_payment_event`, `get_payment_by_charge_id` | SELECT | `telegram_payment_events`, `payments`, `subscriptions` | проверка отдельного события |
| `admin_subscription_chains` | `list_telegram_subscription_chains` | SELECT | `telegram_subscription_chains` | операторская диагностика цепочек |
| `admin_prepare_payment_renewal_recovery` | `prepare_payment_renewal_recovery_confirmation` | SELECT/INSERT/UPDATE | `payment_recovery_confirmations`, `confirmed_payment_reviews` и связанная payment/event evidence | подготовка ручного восстановления продления |
| `admin_confirm_payment_renewal_recovery` | `claim_payment_recovery_confirmation`, `recover_confirmed_renewal_payment`, `release_payment_recovery_confirmation` | UPDATE; SELECT/INSERT/UPDATE/DELETE; SELECT/UPDATE | `payment_recovery_confirmations`, `payment_user_locks`, `subscriptions`, `telegram_subscription_chains`, `confirmed_payment_reviews`, `telegram_payment_events` | ручное восстановление продления |
| `admin_reconcile_payment_event` | `reconcile_payment_event_as_processed` | SELECT/INSERT/UPDATE | `telegram_payment_events`, `payment_user_locks`, `confirmed_payment_reviews` | административная сверка inbox |

Функция `get_operational_queue_summary` динамически делает SELECT COUNT/MIN по фиксированному allow-list:
- `telegram_payment_events`;
- `confirmed_payment_reviews`;
- `payments`;
- `payment_recovery_confirmations`;
- `subscription_cancel_confirmations`;
- `ai_requests`;
- `ai_request_reconciliation_confirmations`;
- `telegram_subscription_chains`;
- `payment_intents` (две отдельные очереди: активные и истёкшие intent).

Набор таблиц фиксирован в исходнике, но SQL строится динамически. Его нужно сохранить как строго статический allow-list при дальнейшей переработке, не превращая его в универсальный произвольный SQL интерфейс.

### 2.4. Account close

| Caller | Функция storage | SQL verb | Таблицы | Purpose / actor |
|---|---|---|---|---|
| `confirm_delete_me` | `get_account_close_subscription_state` | SELECT | `subscriptions`, `telegram_subscription_chains` | проверить состояние подписки после блокировки account-close fence |
| `confirm_delete_me` | `begin_account_close`, `finalize_account_close` | UOW, не прямой SQL wrapper | capability-owned tables | lifecycle account close |

Прямой SELECT находится между двумя UOW lifecycle этапами. Он читает subscription state для принятия решения о внешней отмене Telegram. При миграции его нужно встроить в явно определённый lifecycle read capability и проверить, что fence/authorization остаётся действующим на всём пути.

## 3. Delegator paths, требующие трассировки до конечного SQL

Следующие функции фактически вызываются, но их тело делегирует работу:
- `settle_ai_request_by_id` → `_finish_ai_request(status='settled')`;
- `fail_ai_request_by_id` → `_finish_ai_request(status='failed')`.

В G385 они не классифицируются как прямой SQL в самом wrapper. До GRANT manifest необходимо отдельно проверить конечную реализацию `_finish_ai_request`, точные write-операции и связь с `ai_requests` / `ai_usage`. Не выдавать отдельный доступ только на основании названия wrapper.

## 4. UOW/capability пути, которые не следует смешивать с прямым SQL

Следующие активные wrappers уже используют USER_DATA UOW/capabilities:
- account close: `begin_account_close`, `finalize_account_close`;
- diagnostic finalization: `finalize_diagnostic`;
- financial history, tasks, archived tasks, task schedule history, plan history;
- reminder settings и task reminder delivery snapshot;
- paid-follow-up / sensitive-data delivery authorization;
- expense breakdown save/read/delete;
- privacy consent accept/revoke.

Это отдельный класс доступа. Его нельзя объединять с операторскими payment recovery полномочиями в одну широкую capability.

## 5. Runtime role decomposition — рекомендуемая логическая модель

Это проектная рекомендация, не утверждённые имена PostgreSQL ролей и не разрешение на GRANT:

1. **Bot user-data runtime:** только операции USER_DATA capabilities, прошедшие fence-first transaction contract.
2. **Billing runtime:** минимальные операции для invoice/checkout/payment event и subscription update; точный состав следует выводить из уже существующих payment services и capability contracts, а не из полного набора таблиц.
3. **Operator reconciliation:** отдельные узкие операции ручной сверки payment inbox, recovery, cancellation и AI reconciliation. В идеале отдельный operator process/credential, не общий с публичными handlers.
4. **Reminder/housekeeping worker:** отдельная ограниченная роль или изолированный worker path; SELECT/UPDATE только по reminder таблицам и отдельное DELETE для expiration cleanup. Lease не добавлять до schema approval.
5. **Migration/bootstrap executor:** отдельный вручную запускаемый контур с DDL/backfill полномочиями; не использовать credential обычного bot runtime.
6. **Readiness observer:** read-only проверка точного target/schema/manifest/ownership/grants, без права изменять схему или данные.

Эта декомпозиция снижает blast radius, но увеличивает операционную сложность: если worker и operator handlers остаются внутри одного процесса с одним DATABASE_URL, реальное разделение ролей невозможно без изменения подключения/процессной архитектуры. Capability boundaries в Python сами по себе не создают PostgreSQL security boundary.

## 6. Следующие обязательные работы

1. Проверить конечный SQL путь `_finish_ai_request` и полный AI request reservation lifecycle.
2. Сверить payment handler/service writes с G371–G374 capability ownership, не дублируя их в общий GRANT набор.
3. Построить отдельный callsite/SQL matrix для `storage.py` core tables и startup init.
4. Для каждой таблицы определить не только verbs, но и операции по колонкам, predicates, lock rows, transaction boundaries и ожидаемые affected rows.
5. Определить, можно ли вынести operator reconciliation и reminder worker в отдельные процессы/credentials без запуска второго Telegram poller.
6. Только после этого подготовить role privilege manifest; выбор target DB/schema/roles и фактическая проверка каталогов остаются отдельным owner decision.

## 7. Границы и verification

- Проверены runtime source callsites в `commercial.py`, `bot.py`, `main.py` и соответствующие определения в `commercial_storage.py`.
- Сервисные модули оплаты/возвратов/подписок не импортируют `commercial_storage` напрямую; их вызовы идут через сервисные интерфейсы.
- Неиспользуемые функции не удалялись и не объявлялись dead code.
- Не выполнялись тесты, PostgreSQL/Neon catalog inspection, SQL, миграции, seed, grants, runtime switch, merge, PR или deployment.
- GitHub Actions не запускались.
- Это source inventory, не подтверждение фактического поведения PostgreSQL или production.

## 8. Результат

G385 даёт первичную матрицу caller → verb → table → purpose. Она показывает, что текущий процесс содержит несколько доверенных классов работы: пользовательский data access, billing, operator reconciliation, reminders и housekeeping. Их нельзя безопасно объединить в одну универсальную runtime роль или одну общую capability.

Следующий этап G386: проверить конечные SQL операции `_finish_ai_request`, платежных сервисов и `storage.py`, затем свести их с capability ownership inventory G383/G371. До завершения этого шага GRANT manifest остаётся преждевременным.
