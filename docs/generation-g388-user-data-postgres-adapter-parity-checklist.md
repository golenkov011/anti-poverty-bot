# G388 — USER_DATA PostgreSQL adapter parity checklist

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `a5e180a9eac7516e413478575c7e3ed619ce3fa5` (G387)  
Тип работы: documentation-only parity inventory; без изменения кода, SQL, схемы или БД.

## 1. Назначение

G388 сопоставляет:
- десять обязательных USER_DATA capability contracts из G371;
- конкретные SQLite реализации;
- имеющиеся SQLite-oriented test suites;
- обязательные PostgreSQL-specific parity tests;
- зависимости, которые должны быть готовы до реализации каждого adapter.

Цель — не переписывать SQLite SQL автоматически, а сохранить поведение и security invariants при отдельной PostgreSQL реализации.

## 2. Общие правила приёмки для всех десяти adapters

Каждый adapter допускается к интеграции только при выполнении всех применимых пунктов:

- [ ] Получает то же самое psycopg connection, что Authorization Fence и остальные capabilities данного UoW.
- [ ] Не открывает независимый `get_db()` connection и не выполняет самостоятельный commit.
- [ ] Выполняется внутри ровно одной транзакции UoW.
- [ ] Для чувствительных пользовательских операций первым защищённым ресурсом блокирует точную строку Authorization Fence этого же user ID.
- [ ] Не создаёт отсутствующую fence row в обычном read/authorization path.
- [ ] Использует точные user/record ownership predicates; чужая запись не читается и не изменяется.
- [ ] Проверяет affected-row count или `RETURNING`; stale/missing/conflicting state не трактуется как успех.
- [ ] Сохраняет idempotency, rollback и error semantics SQLite contract.
- [ ] Учитывает PostgreSQL BOOLEAN vs INTEGER по фактическому типу каждой колонки.
- [ ] Использует единый согласованный row mapping; не смешивает tuple indexing с psycopg `dict_row`.
- [ ] Использует явный PostgreSQL SQL и locking; не полагается только на `?` → `%s` замену.
- [ ] Все внешние Telegram/AI/provider calls остаются вне DB transaction.
- [ ] Есть unit tests на fake driver и integration tests на одобренной disposable PostgreSQL 17 базе.
- [ ] Есть тест на rollback при ошибке в середине многошаговой операции.
- [ ] Есть тесты на конкуренцию, где контракт требует сериализации.
- [ ] Полная capability set проходит manager type/construction checks; partial composition отвергается.

Ни один из этих пунктов пока не подтверждён для PostgreSQL USER_DATA adapters. Существующие тесты ниже преимущественно проверяют SQLite поведение.

## 3. Capability-by-capability matrix

### 3.1 Authorization Fence

<badge color="danger">P0 · prerequisite</badge>

- Контракт: `AuthorizationFenceCapability` в `transaction_uow.py`.
- SQLite реализация: `SQLiteAuthorizationFenceCapability` в `sqlite_payment_capabilities.py`.
- Методы: `lock_authorization_fence`, `read_authorization_fence_snapshot`, `transition_authorization_fence`.
- Schema dependency: G374 PostgreSQL artifact `user_authorization_fences`; G376 manifest pinning; exact target/schema remains unapproved.
- Existing tests: `tests/test_user_data_uow.py` (fence-first, missing fence, lifecycle transitions, blocked fence); related SQLite payment capability tests.
- PostgreSQL tests to add:
  - missing row fails closed and is not silently inserted;
  - exact same-user `SELECT ... FOR UPDATE`;
  - concurrent transitions serialize;
  - version compare-and-swap rejects stale version;
  - all reason/block/version CHECK constraints reject invalid state;
  - rollback preserves prior state on downstream failure;
  - cross-user fence cannot authorize another user's operation.
- Blocker: PostgreSQL DDL artifact exists in source but has not been applied or verified against a target; row bootstrap policy and target namespace remain unresolved.

### 3.2 Privacy consent

- Контракт: `UserDataPrivacyConsentCapability`.
- SQLite реализация: `SQLiteUserDataPrivacyConsentCapability` in `sqlite_user_data_capabilities.py`.
- Методы: `get_privacy_acceptance`, `authorize_sensitive_data_delivery`, `get_active_tasks`.
- Main tables: `user_authorization_fences`, `privacy_acceptances`, `action_tasks`.
- Existing tests: `tests/test_user_data_uow.py`, `tests/test_diagnostic_progress_uow.py`, `tests/test_paid_followup_uow.py`.
- PostgreSQL tests to add:
  - current version accepted vs stale version;
  - absent/blocked fence denies data access;
  - consent read requires same-user fence lock first;
  - active task projection is user-scoped and bounded;
  - revoke racing with read/write is serialized under one connection/transaction;
  - read-only projection cannot mutate rows.
- Important: legacy direct `has_privacy_consent()` is not a substitute for this fenced capability.

### 3.3 Lifecycle

- Контракт: `UserDataLifecycleCapability`.
- SQLite реализация: `SQLiteUserDataLifecycleCapability` in `sqlite_user_data_capabilities.py`.
- Методы: `accept_privacy_consent_for_user`, `revoke_privacy_consent_for_user`, `begin_account_close_for_user`, receipt-gated close/revoke operations.
- Tables: fence, privacy acceptance and explicit product-data deletion list; paid payment/audit evidence is preserved.
- Existing tests: `tests/test_user_data_uow.py` — 30 test functions, including atomic revoke, account close, exact cancellation receipt, blocked legacy fence and rollback.
- PostgreSQL tests to add:
  - explicit accept creates/updates consent only through blocked-to-restored fence transition;
  - revoke blocks fence and deletes the approved product-data set atomically;
  - payment/audit evidence remains intact;
  - account-close fence commits before external Telegram cancellation;
  - finalize close requires exact same-user cancellation receipt and exact provider chain;
  - unknown provider cancellation keeps data and blocked fence;
  - any mid-delete failure rolls back the full DB transaction.
- Critical dependency: no FK cascade may silently erase payment/audit evidence; preserve the approved G372 deletion boundary.

### 3.4 Paid follow-up

- Контракт: `UserDataPaidFollowupCapability`.
- SQLite реализация: `SQLiteUserDataPaidFollowupCapability` in `sqlite_user_data_capabilities.py`.
- Methods: paid delivery authorization, progress snapshot, plan calendar/rebalance, archived task read, plan/task history, task reminder snapshot, complete/reschedule/carry-forward.
- Tables include fence, privacy acceptance, subscriptions, action tasks, plan revisions, diagnostic links, task schedule events and reminder rows.
- Existing tests:
  - `tests/test_paid_followup_uow.py` — 26 test functions;
  - `tests/test_paid_task_carry_forward_uow.py` — 5 test functions;
  - related `tests/test_diagnostic_progress_uow.py`.
- PostgreSQL tests to add:
  - entitlement + consent + progress snapshot from one UoW;
  - exact user ownership and no cross-user task disclosure;
  - calendar rebalance updates due date, reminder and schedule event atomically;
  - complete task is idempotent and preserves plan linkage;
  - reschedule rejects invalid/locked/completed tasks;
  - archived task carry-forward creates new task + reminder + link atomically;
  - duplicate title/repeated carry-forward are rejected;
  - row locks and concurrent complete/reschedule/carry-forward cannot create contradictory state.
- Separate reminder delivery worker claim/lease is not part of this adapter parity and still requires separate schema approval.

### 3.5 AI consent

- Контракт: `UserDataAIConsentCapability`.
- SQLite реализация: `SQLiteUserDataAIConsentCapability` in `sqlite_user_data_capabilities.py`.
- Methods: `has_ai_consent`, `set_ai_consent`, `revoke_ai_consent`, `reserve_ai_request`, `authorize_ai_dispatch`, `authorize_ai_answer_delivery`.
- Tables include fence, privacy acceptance, `ai_consents`, `subscriptions`, `ai_usage`, `ai_requests`.
- Existing tests: `tests/test_ai_consent_uow.py` — 13 test functions.
- PostgreSQL tests to add:
  - explicit AI consent requires current privacy consent;
  - AI revoke blocks future reservations without incorrectly revoking general privacy authorization;
  - quota and global budget reservation are atomic under concurrency;
  - no provider dispatch without final authorization;
  - no answer delivery if consent is revoked while provider call is in flight before delivery gate;
  - only settled request with current consents can deliver;
  - reservation and usage rollback together on failure;
  - two concurrent reservations cannot overspend quota/budget.
- Separate G386 blocker: terminal settlement currently also has direct SQL in `_finish_ai_request`; it must be moved to a compatible purpose-bound AI capability or otherwise given a separately approved narrow boundary.

### 3.6 Diagnostic progress

- Контракт: `UserDataDiagnosticProgressCapability`.
- SQLite реализация: `SQLiteUserDataDiagnosticProgressCapability` in `sqlite_user_data_capabilities.py`.
- Methods: `save_progress_record`, `get_progress_record`, `get_completed_profile`, `delete_progress_record`.
- Tables: fence, privacy acceptance, `diagnostic_progress`, `user_answers`.
- Existing tests: `tests/test_diagnostic_progress_uow.py` — 32 test functions, plus `tests/test_user_data_uow.py`.
- PostgreSQL tests to add:
  - save/read/delete require current privacy version and fence lock;
  - user ID and progress row ownership are exact;
  - invalid/unsupported JSON version fails closed;
  - delete remains available after privacy revoke only within approved lifecycle semantics;
  - duplicate message/progress retry is idempotent;
  - no partial update if serialization/DB write fails;
  - profile read never exposes unfinished answers.
- Base PostgreSQL DDL for `user_answers` and `diagnostic_progress` is declared in `storage.py`, but startup currently applies DDL/migration; it must be moved out of normal startup before least-privilege runtime.

### 3.7 Reminder settings

- Контракт: `UserDataReminderSettingsCapability` in `user_data_preference_contracts.py`.
- SQLite реализация: `SQLiteUserDataReminderSettingsCapability` in `sqlite_user_data_reminder_capability.py`.
- Methods: `get_settings`, `update_settings`.
- Tables: fence, privacy acceptance, subscriptions, `user_reminders`, `task_reminders`, `action_tasks`.
- Existing tests: `tests/test_reminder_settings_uow.py` — 11 test functions.
- PostgreSQL tests to add:
  - safe defaults when no settings row exists;
  - consent and paid entitlement rules for enable/schedule changes;
  - disable remains possible after consent/subscription expiry according to existing contract;
  - interval/timezone changes retime due reminders correctly;
  - concurrent settings changes reject stale/ambiguous writes;
  - task reminder schedule update and user settings update remain atomic;
  - boolean/integer mapping matches actual PG column types.
- Worker direct SQL candidate/recheck/advance remains outside this capability and is separately tracked in G384–G386.

### 3.8 Expense breakdown

- Контракт: `UserDataExpenseBreakdownCapability` in `user_data_preference_contracts.py`.
- SQLite реализация: `SQLiteUserDataExpenseBreakdownCapability` in `sqlite_user_data_expense_capability.py`.
- Methods: `save_breakdown`, `get_breakdown`, `delete_breakdown`.
- Tables: fence, privacy acceptance, subscriptions, `expense_breakdowns`.
- Existing tests: `tests/test_expense_breakdown_uow.py` — 8 test functions.
- PostgreSQL tests to add:
  - save requires current consent and active paid access;
  - read requires current consent but follows existing contract for subscription expiry;
  - revoke blocks read;
  - expiry deletes atomically on read;
  - delete remains available under its documented authorization rule;
  - category normalization, duplicate handling and monetary bounds are preserved;
  - JSON TEXT serialization/deserialization is stable;
  - same-user fence lock precedes every access.
- Worker-wide expired-row cleanup is a separate maintenance operation, not a reason to grant arbitrary DELETE to this user-facing capability.

### 3.9 Financial history

- Контракт: `UserDataFinancialHistoryCapability`.
- SQLite реализация: `SQLiteUserDataFinancialHistoryCapability` in `sqlite_user_data_capabilities.py`.
- Method: `get_snapshots`.
- Tables: fence, privacy acceptance, `financial_snapshots`.
- Existing tests: `tests/test_diagnostic_progress_uow.py` — bounded newest-first, consent, fence and limit checks.
- PostgreSQL tests to add:
  - limit 1..12 is enforced;
  - newest-first ordering is deterministic with a stable tie-breaker;
  - only current consent and same-user fence allow the read;
  - another user's snapshots are never returned;
  - empty history is distinct from authorization failure;
  - snapshot fields map exactly to PostgreSQL numeric/integer/text types.
- No write method is part of this history read capability; do not broaden it to snapshot creation.

### 3.10 Diagnostic finalization

- Контракт: `UserDataDiagnosticFinalizationCapability`.
- SQLite реализация: `SQLiteUserDataDiagnosticFinalizationCapability` in `sqlite_user_data_diagnostic_finalization.py`.
- Method: `finalize_diagnostic`.
- Tables: fence, privacy acceptance, user profile, diagnostic progress, financial snapshots, plan revisions, action tasks, task reminders, plan diagnostic links; subscription proof is read within the same UoW.
- Existing tests: `tests/test_diagnostic_progress_uow.py` — atomicity, idempotency, rollback, stale subscription and fence cases.
- PostgreSQL tests to add:
  - all profile/progress/snapshot/archive/task/reminder/link mutations commit atomically;
  - exact retry is idempotent and does not create duplicate plan/snapshot/tasks;
  - changed content under same idempotency identity is rejected;
  - plan/expiry changed after preflight is rejected under transaction lock;
  - failure at each write stage rolls back all previous writes;
  - missing/blocked/stale fence and privacy version fail closed;
  - ownership checks cover every task and linked row.
- This is a multi-table high-risk operation; it should be one complete adapter slice, not a sequence of partially committed writes.

## 4. Existing test coverage inventory (SQLite contract only)

| Test suite | Test functions | Primary coverage |
|---|---:|---|
| `tests/test_user_data_uow.py` | 30 | manager composition, fence, lifecycle, account close, rollback |
| `tests/test_user_data_uow_contracts.py` | 2 | purpose and capability boundary |
| `tests/test_ai_consent_uow.py` | 13 | AI consent, reservation, dispatch and answer delivery |
| `tests/test_diagnostic_progress_uow.py` | 32 | progress, financial history, diagnostic finalization, privacy delivery and profile reads |
| `tests/test_paid_followup_uow.py` | 26 | progress/calendar/task/plan history/reminder delivery |
| `tests/test_paid_task_carry_forward_uow.py` | 5 | atomic carry-forward |
| `tests/test_reminder_settings_uow.py` | 11 | reminder settings and scheduling |
| `tests/test_expense_breakdown_uow.py` | 8 | expense breakdown save/read/delete/expiry |
| `tests/test_premium_plan_settlement_capability.py` | 5 | adjacent payment-proven premium plan creation |

Counts are source inventory, not test execution results. Several suites cover multiple capabilities, so totals must not be interpreted as unique requirements or as PostgreSQL test coverage.

## 5. Cross-cutting PostgreSQL test harness requirements

Before any capability integration tests:
- [ ] use an exact owner-approved disposable PG17 target, not production;
- [ ] use a host allowlist and explicit opt-in environment variables;
- [ ] create a fresh isolated schema/database for each test run or use deterministic cleanup;
- [ ] verify schema fingerprint before test writes;
- [ ] use separate connections to prove concurrency and row-lock behavior;
- [ ] inject commit failure/unknown outcome where supported by the test harness;
- [ ] assert rollback at the database, not only mocked method return values;
- [ ] verify effective role permissions are sufficient and no broader than required;
- [ ] never test with a superuser if the production runtime role is meant to be least-privilege;
- [ ] capture SQLSTATE/domain error mapping without logging connection strings or sensitive row data.

## 6. Gaps that are not solved by adapter parity

1. **Schema/constraints:** G372 table/column mapping still needs exact target schema and approved migration design. Existing shared DDL is not a proof of installed schema.
2. **Fence bootstrap:** version-zero blocked candidate and explicit consent grant rules must be preserved; no automatic restoration from legacy acceptance.
3. **Startup DDL:** G382/G386 must be resolved before runtime role loses DDL privileges.
4. **Direct SQL callers:** G384/G385/G386 paths remain separate work; a complete USER_DATA adapter does not automatically migrate operator reconciliation, worker reminder selection, terms reads or AI terminal settlement.
5. **Payment services:** five service managers remain SQLite-only; payment and subscription adapters need their own parity packet.
6. **Production/legal readiness:** no database readiness work authorizes payment enablement, data migration, production deployment or sales.

## 7. Recommended implementation order

1. Owner-approved target/namespace/recovery (WP-0 in G387).
2. Migration runner/readiness and target fingerprint/security gate.
3. G373 PostgreSQL session/factory integration.
4. Authorization Fence adapter.
5. Privacy consent + Lifecycle adapters.
6. Diagnostic progress + Financial history.
7. Paid follow-up + Reminder settings + Expense breakdown.
8. AI consent/request adapter, then separate AI terminal settlement adapter.
9. Diagnostic finalization.
10. Full ten-capability composition and PostgreSQL 17 parity/concurrency/failure tests.
11. Separate security review and production activation approval.

The order reflects dependencies, not permission to start any unapproved slice. All adapter implementation and DB integration remain separately gated.

## 8. Current status

| Item | Status |
|---|---|
| Backend-neutral contracts | Present |
| SQLite capability implementations | Present in source |
| SQLite-oriented test coverage | Present in source; not executed in this audit |
| PostgreSQL USER_DATA adapters | Missing |
| PostgreSQL parity tests for USER_DATA | Missing |
| Exact disposable PG17 target | Not approved |
| Schema/role/catalog verification | Not performed |
| PostgreSQL runtime readiness | NOT READY / FAIL CLOSED |

## 9. Non-actions

- No source code or tests changed.
- No SQL/DDL/migration was created or executed.
- No Neon or PostgreSQL connection was opened.
- No data was seeded or migrated.
- No runtime backend/configuration was changed.
- No GitHub Actions, merge, PR or deployment was performed.
