# G413-A — Owner approval record: H-LEGACY-CLEANUP

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Decision packet: `docs/generation-g413-legacy-payment-event-reconciliation-deprecation-decision-packet.md`
Decision: **H-LEGACY-CLEANUP APPROVED WITH MANDATORY TEST GATE**

## 1. Owner decision

The owner explicitly approved the narrow cleanup proposed in G413.

## 2. Approved scope

After the mandatory test gate passes on the exact candidate commit:
1. remove only `commercial_storage.py::reconcile_payment_event_as_processed`;
2. remove its import from `tests/test_commercial_storage.py`;
3. remove the three legacy direct-storage tests that exercise only that helper;
4. add a source-level regression assertion that the removed legacy symbol has no production references;
5. retain `payment_entitlement_evidence.py::verify_existing_paid_entitlement`;
6. retain `commercial_storage.py::_has_exact_committed_payment_entitlement`;
7. retain `commercial_storage.py::mark_telegram_payment_event_processed`;
8. retain all G412 fenced typed service/capability behavior and its tests;
9. document the final diff and verification results.

## 3. Mandatory test gate — not yet satisfied

Cleanup MUST NOT begin until all of the following pass on the exact candidate commit:
- all 17 focused G412 reconciliation service/capability tests;
- all 3 focused G412 administrator handler test functions (including parameterized cases);
- the full repository suite using the repository command `pytest -q`.

The test workflow `.github/workflows/tests.yml` is manual-dispatch only and runs the full `pytest -q` suite. At approval time, the known GitHub Actions usage limit had been exhausted and was expected to restore on 2027-01-01. The available GitHub connector can inspect workflow runs but does not expose a workflow-dispatch action. No tests were run as part of this approval record.

If test execution remains unavailable, the legacy helper and its tests MUST remain unchanged. Authored tests or static inspection are not equivalent to a passing run.

## 4. Additional safety conditions

- Re-fetch the active branch and exact parent before any cleanup.
- Confirm the owner has no known external script or undocumented consumer of the legacy importable helper; if one is identified, stop and report it.
- Use a narrow diff only; do not combine this cleanup with other payment work.
- Preserve all entitlement proof behavior used by normal inbox finalization.
- Review exact diff and source references after removal.
- No merge, PR update, release or deployment is included.

## 5. Explicit exclusions

This approval does NOT authorize PostgreSQL adapters, DDL, migrations, database/Neon access, roles, grants, credentials, production configuration, payment flags, refunds, cancellation, entitlement changes, recovery API/worker work, merge, PR, release or deployment.

## 6. Current status

**APPROVED — WAITING FOR TEST GATE.**

At the time this record is written, the legacy helper and its three tests remain in place. No application code or tests have been deleted or modified by this approval record.
