# G67 — pure repository protocol consistency review

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source review completed; no tests/compile/runtime/database activity.

## 1. Artifacts reviewed

- product_repository.py — final blob SHA e920f15e05565db017fa421f4a31a6594662b4b2;
- reminder_repository.py — final blob SHA f32e4bdf562262ff705390bd94c5e53ce21717ab;
- product_repository_contract_fakes.py — final blob SHA 671f45a647fcd0c94a3bc7fccc71692efb38103f;
- tests/test_product_repository_contract.py — final blob SHA 621038ac1914f046fda5e48cf242366a93cfd36f.

## 2. Protocol consistency corrections

A static structural comparison confirmed that the in-memory fake implements all 16 members of the core ProductUnitOfWork Protocol, including owner and atomic diagnostic finalization.

To avoid making one transaction Protocol responsible for unrelated product features, the additional interfaces were separated:
- ProductPlanRepository/ProductPlanUnitOfWork;
- ExpenseBreakdownRepository/ExpenseBreakdownUnitOfWork;
- ReminderSettingsRepository/ReminderSettingsUnitOfWork;
- ReminderQueueRepository/ReminderDeliveryGateway in reminder_repository.py.

This avoids falsely claiming that the core fake already implements plan analytics, expense persistence or the reminder worker queue.

Task reminder state remains part of plan/task operations; user-level reminder preferences are a separate context-bound settings repository.

## 3. DTO validation alignment

- Reminder interval validation now matches the current configured values: 24, 48, 72 and 168 hours.
- daily_time validates HH:MM numeric ranges, not just string length.
- ExpenseBreakdown requires timezone-aware timestamps and expiry after update.
- ReminderOccurrence binds a queue item to an immutable UserDataContext.
- ReminderLease includes exact occurrence, lease identity, owner, expiry and fencing version.
- ReminderDeliveryAuthorization is short-lived and bound to the exact lease ID and fencing version.
- DiagnosticFinalizationCommand requires a versioned HMAC-SHA-256 digest and checks result-link/task-count consistency.

## 4. Remaining risks

1. HMAC calculation and key custody are not implemented; D-02 remains open.
2. ProductPlanRepository, ExpenseBreakdownRepository, ReminderSettingsRepository and ReminderQueueRepository have no concrete adapters.
3. Reminder occurrence/lease schema does not exist; D-06/D-10 remain open.
4. Delivery authorization must serialize with generation close/revoke; a short-lived token alone does not solve the network race.
5. The fake covers the core ProductUnitOfWork only, not the separate plan/expense/reminder repositories.
6. No bot runtime module imports any new pure repository contract.
7. No SQLite/PostgreSQL parity is proven.

## 5. Verification status

- Core Protocol vs FakeProductUnitOfWork: 16/16 members present by static source comparison.
- Test source: 11 functions present.
- No SQLite/PostgreSQL imports, SQL, environment access, DB connections, network calls or live Telegram calls in the pure contract/fake files.
- Tests and Python compilation remain NOT RUN.

## 6. Next step — G68

Prepare a bounded implementation plan for the core ProductRepository SQLite adapter only after G34/D-07/D-08 approvals. Before those approvals, continue only with pure DTO/fake review and static documentation. Do not connect or migrate any database.

## 7. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
