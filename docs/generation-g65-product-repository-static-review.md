# G65 — pure ProductRepository source review and contract corrections

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source review and pure contract corrections completed; tests NOT RUN.

## 1. Files reviewed

- product_repository.py — final blob SHA a1740ec46892d3c814b76abdeb2ecc25c21ff12e;
- product_repository_contract_fakes.py — final blob SHA 671f45a647fcd0c94a3bc7fccc71692efb38103f;
- tests/test_product_repository_contract.py — final blob SHA 621038ac1914f046fda5e48cf242366a93cfd36f;
- G56–G64 API, failure, receipt and restore contracts.

## 2. Corrections applied

1. Task reschedule contract now requires an explicit recorded_at timestamp for schedule events; the fake no longer substitutes new_due_at as event creation time.
2. DiagnosticFinalizationCommand now includes fingerprint_key_version.
3. Fingerprint format is documented as lowercase HMAC-SHA-256 hex digest; actual HMAC calculation/key custody are intentionally not implemented.
4. Finalization DTO validates:
   - expected progress and final answer belong to the same user;
   - plan ID matches the plan-diagnostic link;
   - snapshot ID matches the link;
   - task batch plan IDs match the plan revision;
   - revision task count matches batch length;
   - snapshot and link financial fields/timestamp match.
5. Fake receipt stores key version + digest + exact result.
6. Retry returns the stored result object with already_committed=True.
7. Reuse of operation_id with a different digest or key version returns ProductWriteConflict.
8. Added a test-source case for key-version mismatch; total test functions is now 11.

## 3. Static readback evidence

GitHub readback confirms all three source files contain the expected changes. No SQLite/PostgreSQL import, SQL, environment access, DB connection, network call or runtime integration was introduced.

The receipt is still only in-memory in the fake. No production table, HMAC key or durable operation receipt has been created.

## 4. Remaining contract gaps

- HMAC digest provenance must be verified by a trusted service before repository call; the Protocol accepts an already-built digest and key version.
- D-02 key custody/rotation/recovery remains open.
- Durable product_operation_receipts physical design remains a proposal under G63; no DDL or schema manifest update.
- Fake does not simulate independent database connections, row locks or engine-specific isolation.
- Fake does not prove SQLite/PostgreSQL transaction parity.
- Product repository still lacks complete J1/J2 query/worker APIs for plan calendar/history aggregates, archive/carry-forward, task reminder leases, and final delivery gateway.
- No current bot caller imports product_repository.py.

## 5. Test status

11 test functions are present in tests/test_product_repository_contract.py. All remain NOT RUN. No Python compilation, pytest, runtime tests or Actions were executed.

## 6. Next step — G66

Perform a static protocol completeness review against all 43 PRODUCT rows/49 direct calls and J1–J5 journeys. Add only missing pure method signatures/DTOs to ProductRepository; keep concrete adapters, caller changes and live behavior blocked.

## 7. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
