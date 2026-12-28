# G357-B: atomic diagnostic finalization through USER_DATA UoW

Date: 2026-12-28

## Scope

Move the complete diagnostic finalization operation behind a purpose-bound USER_DATA capability. The operation includes the completed profile, progress deletion, financial snapshot/history trimming, previous-plan archival, reminder disabling, new task/reminder creation, plan revision, and diagnostic linkage.

## Implementation

- Added immutable `DiagnosticFinalizationCommand` and `UserDataDiagnosticFinalizationCapability` contracts.
- Added the capability to `UserDataComposedUnitOfWork` and `UserDataCapabilitySet`.
- Wired the capability through `DefaultTransactionManager`.
- Added `SQLiteUserDataDiagnosticFinalizationCapability` in its own adapter module.
- The adapter requires the same-user Authorization Fence to be locked first, an unblocked fence, and the exact current privacy-consent version before reading progress or writing diagnostic data.
- The existing progress validator is reused, including schema-version normalization and `last_message_id` validation.
- Preserved the final-step progress match, submitted income-stability answer, idempotent retry check, snapshot retention limit, prior-plan archival, reminder state, task scheduling, plan revision and diagnostic link.
- Replaced the legacy multi-table transaction in `commercial_storage.finalize_diagnostic` with the USER_DATA UoW.
- Updated the diagnostic comparison and `/financial_history` rendering to consume the typed financial-history snapshot objects returned by G357-A. This also removes the remaining direct legacy financial-history read from diagnostic completion.
- Consent failure is surfaced as a storage error rather than the boolean idempotent-retry result, so the existing Telegram handler cannot mistake a rejected finalization for a successful diagnostic.
- Kept the new SQLite finalization adapter in a dedicated module rather than expanding the already-large general user-data adapter file.
- Added `authorize_diagnostic_delivery`: the handler rechecks the current privacy version and unblocked Authorization Fence immediately before the diagnostic report, then checks again before the separate comparison message. Database errors fail closed and clear the FSM state.
- The second check prevents a consent revocation after the first Telegram send from allowing the comparison message to be sent. A revocation after the final DB check but before Telegram accepts a message cannot be made atomic with the external Telegram API; this narrow network race is documented rather than overstated.

## Tests authored

Added thirteen focused test functions for:
- successful atomic finalization of profile, snapshot, tasks, reminders, revision and diagnostic link;
- exact idempotent retry without duplicate snapshot or tasks;
- missing privacy consent and blocked Authorization Fence;
- mismatched submitted answers;
- delivery allowed only with current consent and an unblocked fence;
- delivery rejection for missing consent, stale privacy version, blocked fence and missing fence lock;
- consent revoked after successful finalization but before delivery;
- transaction rollback when plan-revision insertion fails.

## Constraints and verification

- No DDL, schema changes, migrations, new dependencies, or production database operations.
- PostgreSQL USER_DATA remains fail-closed because a PostgreSQL adapter is not implemented.
- Tests have been authored but **not executed**. GitHub Actions minutes remain exhausted until the scheduled quota reset; no local clone/runtime is available in this workflow.
- No build, lint, live Telegram, Infrlo, Neon, or production verification is claimed.
- This change is source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; it is not merged or deployed.
