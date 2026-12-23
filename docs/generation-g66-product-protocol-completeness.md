# G66 — ProductRepository protocol completeness review for PRODUCT journeys

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: pure interface additions/readback-verified; no adapter, runtime integration or tests executed.

## 1. Scope

Compared all 43 PRODUCT caller/API rows and 49 direct calls from G54 against J1–J5 in G55 and the repository API delta in G56.

The result is a pure contract expansion. It does not activate any feature and does not change existing storage behavior.

## 2. Additions to product_repository.py

New immutable DTOs:
- PlanProgress;
- RepeatedlyRescheduledTask;
- ExpenseBreakdown;
- ReminderSettings;
- TaskReminder.

New immutable DTOs: PlanProgress, RepeatedlyRescheduledTask, ExpenseBreakdown, ReminderSettings and TaskReminder.

Separate context-bound interfaces were added to keep transaction boundaries explicit:
- ProductPlanRepository/ProductPlanUnitOfWork: calendar/history, adherence/progress, repeated-reschedule/archive queries, carry-forward, rebalance and task-reminder writes;
- ExpenseBreakdownRepository/ExpenseBreakdownUnitOfWork: report save/get/delete/expiry cleanup;
- ReminderSettingsRepository/ReminderSettingsUnitOfWork: user-level reminder preference read/write.

The core ProductUnitOfWork remains the smaller atomic profile/progress/snapshot/plan/task transaction contract and is fully implemented by the in-memory fake.

ReminderSettings validation matches current configured interval options 24/48/72/168 hours and validates HH:MM range. It does not perform IANA timezone lookup; concrete adapter/service must validate timezone names with the approved timezone database behavior.

## 3. Separate reminder queue/delivery contracts

Added pure module:
- reminder_repository.py
- final blob SHA: f32e4bdf562262ff705390bd94c5e53ce21717ab.

It defines:
- ReminderOccurrence with immutable UserDataContext;
- ReminderLease with exact lease ID, owner, expiry and fencing version;
- ReminderDeliveryReceipt;
- short-lived ReminderDeliveryAuthorization bound to exact lease/fence;
- ReminderQueueRepository Protocol;
- ReminderDeliveryGateway Protocol.

The separation is intentional:
- product reminder preferences and task reminder rows are generation-scoped PRODUCT data;
- due queue/lease/UNKNOWN/send reconciliation is a durable worker/side-effect boundary;
- Telegram send remains outside database transaction;
- D-06/D-10 are still mandatory before concrete queue/worker/delivery implementation.

No reminder scheduler, Telegram client, DB adapter or physical lease schema was added.

## 4. Journey coverage

| Journey | Contract coverage | Remaining blockers |
|---|---|---|
| J1 diagnostic/profile/progress/history | UserDataContext UoW, finalization command/receipt, snapshots | Durable receipt schema/keying, adapters, D-07/G34 |
| J2 plans/tasks/calendar/history/carry-forward | Plan/task DTOs and context-bound query/transition signatures | Exact composite key/FK/index design, adapters, D-07/G34 |
| J3 expense analysis | ExpenseBreakdown save/get/delete/expiry signatures | Retention and deletion policy D-08; adapter |
| J4 debt/savings wizards | Explicit FSM-only context binding documented in G55 | Caller integration and stale FSM invalidation; no persistent table currently required |
| J5 reminders | Preference/task reminder DTOs + separate occurrence/lease/delivery Protocols | D-06/D-10, durable occurrence/lease schema, adapters, delivery tests |

## 5. Static safety review

Readback confirms:
- ProductRepository and the separate plan/expense/reminder-settings Protocols remain pure and unused by current bot runtime;
- reminder_repository.py contains Protocols/DTOs only;
- no SQLite/PostgreSQL imports, SQL, environment access, DB connection, network call or live Telegram send;
- no existing bot caller imports the new modules;
- no tests were run.

## 6. Important limitations

- Method signatures are design contracts; there are no concrete implementations.
- Some aggregates return a domain summary DTO that must be reconciled with exact current handler formatting.
- Reminder occurrence/lease persistence is not represented in current schema; G46/G49 manifests must be updated after D-06/D-10 approval.
- A short-lived delivery authorization is not sufficient by itself unless revoke/close serializes with send authorization and the send outcome is reconciled.
- Expense cleanup must be generation-scoped and must not erase unrelated consent/payment/accounting evidence.
- No current schema change is approved.

## 7. Next step — G67

Perform a static consistency pass across product_repository.py, reminder_repository.py, product_repository_contract_fakes.py, G56–G64 and the G49 manifest. Correct naming/type/validation mismatches only in pure artifacts; do not build concrete adapters or change callers.

## 8. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
