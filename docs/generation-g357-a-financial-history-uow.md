# G357-A — consent-fenced financial history reader

Status: source and regression tests authored; execution not verified. This is one independent slice of G357, not completion of diagnostic finalization.

Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`

## Changes

- Added immutable `FinancialHistorySnapshot` and backend-neutral `UserDataFinancialHistoryCapability`.
- Added the capability to the USER_DATA capability set and composed UoW.
- Added `SQLiteUserDataFinancialHistoryCapability`. It requires the caller-owned transaction and same-user Authorization Fence lock, checks the fence is unblocked, checks the exact privacy-consent version, validates a 1–12 record limit, and returns a bounded newest-first immutable projection.
- Composed the capability in the SQLite USER_DATA builder and transaction manager.
- Added `get_financial_snapshots_with_consent()` in `commercial_storage.py`. It locks the fence, reads the current privacy acceptance, and obtains history through the capability in the same transaction.
- Updated `/financial_history` to use the UoW wrapper instead of separate consent preflight plus legacy storage read.
- Added regression tests for newest-first bounded reads, same-user isolation, missing consent, blocked fence, missing fence lock, and invalid limit.

## Safety and compatibility

- No DDL, schema, table, column, index, migration, or dependency changes.
- No paid-subscription requirement was introduced; financial history remains available based on current privacy consent, matching prior product behavior.
- PostgreSQL remains fail-closed because there is no PostgreSQL USER_DATA adapter.
- The legacy `get_financial_snapshots()` helper remains available for compatibility, but the inspected `/financial_history` handler no longer calls it.
- Tests have been authored but not executed. GitHub Actions quota remains unavailable until its previously recorded reset date, 2027-01-01. No build, runtime, production, Telegram, or database verification is claimed.

## Remaining G357 work

The critical finalization race remains unresolved. `commercial_storage.finalize_diagnostic()` still needs to move its entire profile/progress/snapshot/plan/task/reminder/revision/link transaction under the same-user Authorization Fence and exact current privacy consent. Do not treat this history-read slice as closing that separate write-side risk.

Next implementation order:
1. Add a dedicated diagnostic-finalization contract and SQLite capability.
2. Preserve exact progress validation and the completed-profile plus matching-snapshot idempotency proof.
3. Keep all finalization writes in one transaction and test rollback after injected mid-transaction failures.
4. Replace the legacy finalization body with the UoW wrapper.
5. Review and run the focused/full tests when Actions quota is restored.
