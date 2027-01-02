# G368: subscription snapshot fence for diagnostic plan finalization

Date: 2026-12-28

## Problem

The final diagnostic handler selected its action-plan horizon and checkpoint tasks from `get_subscription()` before entering the atomic USER_DATA finalization transaction. A subscription could expire, be replaced, or change plan between that read and the commit. The profile, snapshot and tasks were atomic, but the entitlement snapshot used to shape the plan could be stale.

## Change

- Added optional `expected_subscription_plan` to `DiagnosticFinalizationCommand`, constrained to `None`, `helper`, or `premium`.
- The handler validates that an active subscription has a supported plan and passes the observed plan into finalization.
- The SQLite diagnostic-finalization capability re-reads the user's active subscription row inside the same transaction that checks the Authorization Fence and current privacy acceptance and writes profile, financial snapshot, task archive/new tasks, reminders, plan revision and diagnostic linkage.
- The adapter normalizes legacy naive timestamps as UTC, checks expiry against the command's transaction timestamp, and compares the currently active plan with the preflight snapshot.
- A mismatch or expired entitlement fails closed with a retryable storage error; no diagnostic profile, snapshot or plan writes are committed.
- Existing free users remain supported by requiring that no active, unexpired subscription exists when the expected plan is `None`.

## Tests authored

Added three focused cases to `tests/test_diagnostic_progress_uow.py`:
- reject when the active plan changed from the preflight snapshot;
- reject when the subscription expires before atomic finalization;
- accept a matching active premium subscription and preserve its 90-day checkpoint.

The shared test fixture now includes the existing `subscriptions` table shape. Tests were authored but not executed.

## Boundaries and verification

- No DDL, schema migration, dependency, production DB, payment-provider or deployment changes.
- No new subscription entitlement is granted; the finalizer only verifies the same plan snapshot used by the handler.
- Source-only on `integration/final-diagnostic-polling-postgres-2026-12-21`; not merged or deployed.
- GitHub Actions remains unavailable under the known quota restriction; no test/build/lint result is claimed.
