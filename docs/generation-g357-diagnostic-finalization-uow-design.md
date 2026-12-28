# G357 — diagnostic finalization and financial history UoW design

Status: design/audit only. No runtime code, tests, SQL, schema, migration, database, Telegram, deployment, or merge changes in this slice.

Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`

## 1. Verified current behavior

The current `commercial_storage.finalize_diagnostic(answers, result, task_titles, horizon_days)` performs one SQLite storage transaction containing all of the following:

1. Reads and validates the persisted `diagnostic_progress` row, including the final-step marker and exact submitted-answer match.
2. On retry when progress is absent, verifies the completed `user_answers` profile and a matching `financial_snapshots` row, then returns `False` without creating another plan.
3. Writes the completed user profile.
4. Deletes the in-progress diagnostic row and requires exactly one row to be deleted.
5. Inserts a financial snapshot and trims history to the newest 12 records.
6. Finds the prior active plan, archives its open/completed tasks, and disables its task reminders.
7. Creates the new action tasks and their task reminders.
8. Inserts the action-plan revision and diagnostic linkage.

This is a cohesive atomic operation. Moving only the snapshot insert or only the profile write would leave privacy-revoke races and partial plan state possible.

The current implementation uses `get_db()` directly and does not acquire the same-user Authorization Fence in the same transaction. The current `/financial_history` handler checks `has_privacy_consent()` and then separately calls `get_financial_snapshots()`; consent can be revoked between those two operations.

The current UoW already provides `authorization_fence`, `privacy_consent`, and `diagnostic_progress`, but has no finalization capability and no dedicated financial-history snapshot capability. The SQLite USER_DATA capability builder composes the existing capabilities in `sqlite_payment_capabilities.py`. PostgreSQL USER_DATA remains fail-closed and has no adapter.

## 2. Required authorization and lock order

Every operation must use one USER_DATA UoW and acquire the user's existing Authorization Fence before any diagnostic/profile/snapshot/plan row access.

For a new finalization:
- Require an existing fence row, unblocked state, and exact current privacy-consent version.
- Read and validate progress only after the fence is locked.
- Keep profile write, progress deletion, snapshot insert/retention, previous-plan archive, reminder disable, task/reminder creation, revision insert, and diagnostic-link insert in the same transaction.
- Any mismatch or SQL error must roll back all writes.
- Do not create a missing unblocked fence as a side effect of finalization.

For an idempotent retry:
- Preserve the existing completed-profile plus matching-snapshot proof.
- Return the existing no-op result only after the same fence and current consent checks.
- Do not create a second plan, snapshot, revision, or reminder set.

## 3. Proposed backend-neutral contracts

Add a narrow `UserDataDiagnosticFinalizationCapability` to `transaction_uow.py` with two operations:

- `finalize_diagnostic(...)`: atomically validates progress or the existing idempotent completion proof and commits the complete profile/snapshot/plan generation. It returns the existing boolean contract (`True` for newly finalized, `False` for an already committed matching result).
- `get_financial_snapshots(...)`: returns a bounded immutable snapshot projection, or no result when current consent/fence is unavailable.

The exact input must carry the submitted diagnostic data, computed financial result values, normalized task titles, due-day schedule, current privacy version, and timezone-aware timestamp. Keep calculation and title/horizon validation at the existing application boundary; the adapter remains authoritative for persisted progress equality, consent, ownership, idempotency, and atomic writes.

Use an immutable backend-neutral snapshot record for the history projection. Do not return a raw database row or connection.

Compose the new capability through:
- `UserDataCapabilitySet`
- `UserDataComposedUnitOfWork`
- `SQLiteUserDataDiagnosticFinalizationCapability`
- `sqlite_capability_builder()`

Do not add a generic raw SQL or generic user-data write surface.

## 4. Application wiring

Change `commercial_storage.finalize_diagnostic` into a validation/orchestration wrapper:
- preserve all existing input validation and due-day calculation;
- obtain the current explicit privacy acceptance version inside USER_DATA UoW after locking the fence;
- invoke the capability once;
- remove the old direct `get_db()` transaction implementation after the new capability is fully wired.

Add a narrow storage wrapper for financial history that:
- opens USER_DATA UoW;
- locks the same user's fence first;
- obtains the current privacy acceptance;
- returns no data when consent is missing, stale, or blocked;
- delegates the bounded read to the new capability.

Update `/financial_history` to use that wrapper and remove the separate `has_privacy_consent()` preflight. Keep its user-facing messages and formatting unchanged.

The financial history read must not be coupled to paid subscription status: the existing command only requires current privacy consent.

## 5. Required regression tests

Add focused tests for:
1. Successful finalization creates exactly one profile, snapshot, plan revision, diagnostic link, task set, and reminder set.
2. Repeating the same already-committed finalization returns `False` and creates no duplicates.
3. Missing progress with a mismatched completed profile is rejected.
4. Missing or mismatched snapshot proof is rejected on the idempotent path.
5. Persisted progress at the wrong step is rejected.
6. Submitted answers that differ from persisted progress are rejected.
7. Missing fence, blocked fence, missing privacy acceptance, and stale privacy version all fail closed.
8. Fence acquisition is required before diagnostic capability access.
9. A forced failure after profile/snapshot writes rolls back profile, progress deletion, snapshot, archive, tasks, reminders, revision, and diagnostic link together.
10. Financial history returns the bounded newest-first records only under current consent.
11. Revocation racing with history/finalization serializes through the same fence; there is no separate-preflight window.
12. The history limit is validated and bounded, and no unrelated user's rows are returned.

Tests must assert resulting database state, not only internal method calls.

## 6. Explicit non-goals and safety boundaries

- No new tables, columns, indexes, DDL, or migrations.
- No PostgreSQL adapter in this slice; PostgreSQL continues to fail closed for USER_DATA.
- No changes to payment, Telegram provider calls, reminder delivery, or account-close behavior.
- No production database access, Neon operation, deployment, merge, or runtime activation.
- No claim of passing tests until they are actually run after the Actions quota is available.

## 7. Implementation order

1. Add contract types/protocol and composition wiring.
2. Add SQLite capability with transaction/fence enforcement and atomic finalization.
3. Add focused tests for capability outcomes and rollback.
4. Replace the legacy finalization body with the UoW wrapper.
5. Add the immutable financial-history projection and SQLite read capability.
6. Replace the `/financial_history` separate-preflight path.
7. Run focused and full tests when the runner quota is available; review the final diff before any later approval-gated integration.
