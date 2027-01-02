# Generation G346 — A4.1 atomic paid task mutations

Date: 2026-12-28

## Scope

This increment extends the A4.1 paid follow-up transaction boundary from `/progress` to `/done` and `/reschedule`. Changes are source-code and test only on the active integration branch.

## Implemented

- Extended `UserDataPaidFollowupCapability` with narrowly scoped task operations:
  - `complete_task_and_rebalance`
  - `reschedule_task`
- Added immutable `PaidFollowupTaskCompletionResult` for the completion response.
- Both operations require the caller-owned USER_DATA transaction and the same user's Authorization Fence to be locked first.
- Both operations fail closed unless:
  - the fence exists and is not dispatch-blocked;
  - the exact current privacy-consent version exists;
  - an active paid subscription exists and has not expired.
- `/done` now completes the owned open task, disables its reminder, runs the existing overdue-calendar adaptation algorithm on the same connection, and reads the resulting progress counts before the UoW commits.
- `/reschedule` now updates the owned open task, locks the manually selected date, appends the manual schedule event, and creates or resets its reminder in the same UoW.
- The existing user-facing checkpoint messages and calendar adaptation notice are preserved.
- The established calendar adaptation algorithm was extracted to backend-neutral `task_schedule.py`; the storage layer supplies its existing placeholder-aware executor, while the SQLite UoW supplies the owning connection executor. This avoids a dependency from the transaction adapter back into the command/storage module.

## Tests authored

New file: `tests/test_paid_followup_mutations.py`.

Five test functions cover nine parameterized execution cases:
- completion, reminder disablement and overdue adaptation;
- completion blocked by missing consent, blocked fence or missing active entitlement;
- reschedule, manual history and reminder update;
- reschedule blocked by missing consent, blocked fence or missing active entitlement;
- missing task does not create schedule history.

## Verification status

Tests were authored but were not executed. The local checkout remains unavailable, and GitHub Actions minutes were previously exhausted until 2027-01-01. Therefore this increment is not reported as test-passing or runtime-verified.

## Explicitly not changed

- No PostgreSQL user-data adapter; PostgreSQL remains fail-closed for this UoW.
- No DDL, schema migration, database access, production settings, Telegram API call, deployment, merge or change to `main`.
- No other paid follow-up commands were migrated in this increment.
- This does not close the separate AI consent, reminder-delivery race, recurring-consent or full writer-coverage findings from G337–G344.

## Commits

- Test contract: `22eaf8477159165829b796d759bbf831799c92c1`
- UoW contract: `177ced36c1beb7eb298c0206e794447569f36cdd`
- SQLite implementation: `1bd4a20ab96b0b197244dd0e0f6c2f7a68df14ec`
- Telegram command integration: `8289bd1ac8176c38cc30eb18a5498c221d26d38c`
- Shared scheduling policy extraction: `6e88fc91305be47f4ca42fa7dedeb02056989e41`
- Storage adapter wiring: `10613cb738c9fbf757ac9059f4743e0befc7222c`
- SQLite UoW decoupling: `4251239202f4e4763a6ea26d455109d80c05b5cf`
- Backend executor wiring correction: `6a2244e49dcbd9b5eeda3d17dbca4b719bf30997`
