# G413 — Legacy payment-event reconciliation deprecation decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 624b97ed43d11eeb4eb37fe32d0ef4f30cd25cb6
Status: SOURCE AUDIT AND OWNER DECISION PACKET ONLY — NO DELETION OR CODE CHANGE AUTHORIZED.

## 1. Purpose

G412 introduced the fenced, typed reconciliation path used by the administrator command:

`/payment_event_reconcile TELEGRAM_CHARGE_ID`

G412 deliberately left the older storage helper in place. G413 audits whether that helper still has production callers and whether it can be removed without deleting a required behavior.

## 2. Source inventory findings

The active branch tree contains 52 Python source files outside `tests/`. They were inspected for direct references to:
- `reconcile_payment_event_as_processed(`
- `reconcile_telegram_payment_event_as_processed(`

Results:
- The only production command caller is `commercial.py::admin_reconcile_payment_event`, and it calls the new service `reconcile_telegram_payment_event_as_processed`.
- `payment_confirmation_service.py` defines that new service.
- `commercial_storage.py::reconcile_payment_event_as_processed` remains as a legacy storage function, but no production Python source file calls it.
- No other production module in the active branch references the legacy function.

Exact current source locations at the audited parent:
- `commercial.py`: new command handler around line 4249; service call around line 4265.
- `payment_confirmation_service.py`: new service around line 104.
- `commercial_storage.py`: legacy helper definition around line 4289.

This is a repository-source inventory, not proof that no external script or undocumented consumer imports the helper.

## 3. Remaining references in tests

`tests/test_commercial_storage.py` still imports the legacy function and invokes it four times across three tests:
1. `test_stale_payment_event_reconciles_only_when_exact_entitlement_exists`
   - verifies exact entitlement, a later renewal, unchanged subscription expiry/latest charge, and idempotent second call;
2. `test_stale_payment_event_reconciliation_refuses_without_entitlement`
   - verifies that an event without a committed entitlement remains received;
3. `test_stale_payment_event_reconciliation_refuses_payment_in_refund_pending`
   - verifies that a refund-pending payment is not reconciled.

These tests exercise the legacy direct-storage path, not the current Telegram command.

## 4. Shared code that must remain

Do NOT remove the shared evidence verifier or its storage compatibility wrapper as part of this cleanup.

- `payment_entitlement_evidence.py::verify_existing_paid_entitlement` is the canonical read-only proof.
- `commercial_storage.py::_has_exact_committed_payment_entitlement` is used by normal inbox finalization at two existing call sites (around lines 1607 and 1661), in addition to the legacy helper.
- `sqlite_payment_capabilities.py` also uses the canonical verifier in the new typed path.

The separate `commercial_storage.py::mark_telegram_payment_event_processed` function is not the same function and was not approved for removal. Its callers and semantics are outside this G413 scope.

## 5. Legacy helper risk

The legacy `reconcile_payment_event_as_processed`:
- opens its own database connection through `get_db()`;
- reads the event and acquires a per-user payment lock;
- verifies existing entitlement;
- resolves a matching review row and marks the inbox event processed in its own transaction;
- does not acquire/check the Authorization Fence;
- bypasses the typed caller-owned payment UoW used by G412.

It is not currently reachable from the repository's production Python call graph, based on the source inventory above. However, the function remains importable and its direct-storage behavior is still exercised by tests.

The new G412 service provides a stronger boundary: SQLite-only fail-closed guard before the initial read, same-user Authorization Fence first, payment lock second, transactional owner re-read, typed outcomes, and atomic review/inbox update.

## 6. Coverage comparison

The new G412 service tests already cover the principal behavior preserved by the three legacy tests:
- exact existing entitlement with no entitlement mutation;
- an earlier payment event after a later renewal;
- no exact entitlement;
- refunded and refund-pending payment refusal;
- idempotent already-processed event;
- transactional rollback and concurrent duplicate calls.

These new tests are authored but have not yet been executed. Therefore they are not yet sufficient evidence to delete the older tests or helper.

## 7. Recommended owner decision

**Recommendation: approve a narrow H-LEGACY-CLEANUP only after G412's focused and full pytest suites pass.**

Proposed cleanup scope:
1. remove `commercial_storage.py::reconcile_payment_event_as_processed`;
2. remove its import from `tests/test_commercial_storage.py`;
3. remove the three legacy direct-storage tests only after confirming equivalent G412 service coverage remains;
4. keep `verify_existing_paid_entitlement`;
5. keep `_has_exact_committed_payment_entitlement` and `mark_telegram_payment_event_processed`;
6. add a source-level regression check or static audit assertion that the removed legacy symbol has no production references;
7. document that the administrator command is exclusively routed through the fenced typed service.

Alternative: retain the legacy function temporarily if tests cannot run or if an external consumer is discovered. If retained, mark it as deprecated in a separate approved change and do not route any new caller to it.

## 8. Required gates before cleanup

- G412 focused tests and full pytest suite must pass on the exact candidate commit.
- The active branch must be re-fetched before editing; no stale parent assumptions.
- Confirm no external consumer is known to the owner.
- Keep the cleanup isolated from any new payment behavior, PostgreSQL adapter, migration, or deployment work.
- Review the diff for removal of only the legacy helper and redundant tests.
- No merge, PR update, release, or deployment is included.

## 9. Explicit non-actions

G413 changes no application code or tests. It creates no DDL, migration, database, Neon, PostgreSQL, role, grant, credential, service, API, worker, payment flag, or runtime setting. It does not remove any function or test. It does not alter payment, refund, subscription, or entitlement behavior. No tests were run.

## 10. Owner decision requested

Choose one:
- **H-LEGACY-CLEANUP** — approve the narrow cleanup described above, with execution gated on G412 tests passing;
- **KEEP** — retain the legacy helper and tests for now;
- **OTHER** — request a different scope.

This packet does not treat the previous H-SOURCE approval as authorization to delete the legacy helper. A separate owner decision is required.
