# G414-A — Owner approval: H-LEGACY-INBOX-FINALIZER-CLEANUP

- Date: 2026-12-29
- Decision: **APPROVED WITH MANDATORY TEST GATE**
- Decision packet: `docs/generation-g414-legacy-payment-inbox-finalizer-audit-and-decision-packet.md`
- Approved parent: `c0ac347a9c2dd8c571696f91b9a90452e8c89c5a`
- Active branch: `integration/final-diagnostic-polling-postgres-2026-12-21`

## Approved scope

The owner approves the narrow cleanup described in G414:

1. Remove only `commercial_storage.mark_telegram_payment_event_processed`.
2. Remove its import from `tests/test_commercial_storage.py`.
3. Rewrite the inbox idempotency/review test so it verifies receipt persistence, review transition, pending-queue behavior and redelivery idempotency without treating a receipt as proof of entitlement.
4. Rewrite the unresolved-payment-activity test so unresolved receipt activity continues to block checkout and is not cleared without exact paid-entitlement evidence.
5. Add a source-level assertion that production code has no references to the removed helper.
6. Retain `payment_entitlement_evidence.verify_existing_paid_entitlement`.
7. Retain `commercial_storage._has_exact_committed_payment_entitlement`.
8. Retain the G412 fenced typed reconciliation service/capability and its tests.

## Mandatory execution gate

No helper or test deletion/rewrite may be committed until all of the following pass on the exact candidate commit:

- all 17 focused G412 reconciliation service/capability tests;
- all 3 focused G412 admin-handler test functions;
- the complete `pytest -q` suite.

A test result from another commit, stale CI run, static inspection, or an unexecuted test file does not satisfy this gate. If tests cannot be run or any test fails, preserve the legacy helper and existing tests unchanged; report the blocker and continue only with non-destructive analysis/documentation.

GitHub Actions quota was previously exhausted and expected to reset on 2027-01-01. Do not claim tests passed without an actual run on the exact candidate commit.

## Explicit exclusions

This approval does not authorize PostgreSQL adapter work, SQL/DDL/migrations, database or Neon access, recovery API/worker work, production configuration, payment enablement, PR creation/update, merge, release or deployment.

No code or test changes are authorized before the mandatory test gate is satisfied.
