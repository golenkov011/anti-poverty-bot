# G414 — Legacy payment inbox finalizer audit and owner decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Audited commit: 8e51abc3fdff83279edea588e914ae3fc584f80a
Status: SOURCE AUDIT AND OWNER DECISION PACKET ONLY — NO CODE OR TEST CHANGES.

## 1. Purpose

G413 separately addresses the old `commercial_storage.reconcile_payment_event_as_processed` helper. This audit examines the distinct `commercial_storage.mark_telegram_payment_event_processed` helper, which G413 explicitly excluded from its cleanup scope.

No prior G413 approval is treated as authorization to remove or alter this second helper.

## 2. Production-source caller inventory

The active branch contains 52 Python source files outside `tests/`. They were scanned for:
- `mark_telegram_payment_event_processed`
- `mark_telegram_payment_event_review`
- `get_telegram_payment_event_status`

Findings:
- `commercial_storage.py::mark_telegram_payment_event_processed` is defined at approximately line 1621.
- No other production Python source file references this function.
- `commercial.py`, `bot.py`, `main.py`, `payment_confirmation_service.py` and `sqlite_payment_capabilities.py` do not call it.
- The function is imported and called only by `tests/test_commercial_storage.py` in the repository source inventory.
- This inventory cannot prove that no external script or undocumented consumer imports the still-public Python function.

## 3. Current helper contract

The function:
1. opens its own connection through `get_db()`;
2. reads the inbox event and returns success immediately if already processed;
3. accepts only `received` or `needs_review` events;
4. obtains the per-user `payment_user_locks` lock and re-reads the event;
5. calls `_has_exact_committed_payment_entitlement`, which delegates to the canonical read-only verifier;
6. marks the inbox event processed only if exact paid-entitlement evidence is VERIFIED.

The canonical verifier requires a coherent exact proof across:
- the payment row and its paid status;
- the payment intent and its paid status;
- the active subscription;
- exactly one matching active subscription chain;
- immutable identity, amount, currency, charge and expiry relationships.

A bare durable inbox receipt is not sufficient proof. The helper does not acquire the Authorization Fence and owns its own transaction, unlike the G412 typed service/capability path.

## 4. Test-only callsites and source-level inconsistency

The test fixture `commercial_db` creates a fresh temporary SQLite database, calls `storage.init_db()` and `init_commercial_db()`, and does not seed a payment, paid intent, subscription or subscription chain.

Two tests nevertheless expect the helper to mark a receipt-only event processed:

1. `tests/test_commercial_storage.py::test_telegram_payment_event_inbox_is_idempotent_and_tracks_review` (around lines 2375–2405)
   - records an inbox event;
   - moves it to `needs_review`;
   - verifies it appears in the pending queue;
   - calls `mark_telegram_payment_event_processed` twice and expects `True`;
   - no payment, paid intent, active subscription or subscription chain is created in this test.

2. `tests/test_commercial_storage.py::test_unresolved_payment_activity_blocks_new_checkout_until_reconciled` (around lines 2705–2730)
   - records an inbox event;
   - verifies unresolved activity exists;
   - calls `mark_telegram_payment_event_processed` and expects `True`;
   - only afterwards creates a payment intent;
   - no pre-existing paid entitlement evidence is created before the helper call.

Under the helper's current implementation and the canonical verifier contract, both receipt-only calls lack the required proof and should return `False`, not `True`. This is a source-level contradiction, not a reported test-run result. No test command was run, so no runtime failure is claimed.

The separate G412 tests exercise successful processing only with exact entitlement evidence and the typed fenced capability.

## 5. Recommendation

Recommendation: **H-LEGACY-INBOX-FINALIZER-CLEANUP**, a separate, narrowly scoped cleanup, subject to owner approval and successful test verification.

Proposed scope:
1. remove only `commercial_storage.mark_telegram_payment_event_processed`;
2. remove its import from `tests/test_commercial_storage.py`;
3. revise the inbox idempotency/review test so it tests receipt persistence, review transition, pending-queue visibility and redelivery idempotency without pretending a receipt alone proves paid access;
4. revise the unresolved-activity test so it preserves the invariant that an unresolved receipt blocks new checkout; do not clear it by bypassing paid-entitlement proof;
5. retain `payment_entitlement_evidence.verify_existing_paid_entitlement`;
6. retain `commercial_storage._has_exact_committed_payment_entitlement`, which is used by normal inbox finalization and other existing paths;
7. retain the G412 fenced typed reconciliation service and capability;
8. add a source-level assertion that the removed symbol has no production references;
9. review the exact diff and document all test results.

Why removal is preferred over repairing the legacy helper:
- it has no production caller in the audited source tree;
- it duplicates the purpose of the newer typed fenced path;
- it owns its own connection/transaction and does not acquire the Authorization Fence;
- its current tests encode a weaker behavior than its own exact-entitlement contract;
- the G412 path already owns the safe operator reconciliation workflow.

Alternative: KEEP the helper but revise tests to construct exact paid-entitlement evidence before expecting success. This retains a second direct-storage finalizer with no current production caller and no Authorization Fence; it is not recommended.

## 6. Required gates

- Owner must explicitly approve this separate cleanup; G413 approval does not cover it.
- Before any code deletion, fetch the exact active branch head and inspect the complete diff.
- Confirm the owner knows of no external consumer; if one is identified, stop and report it.
- Run the focused inbox/finalization tests and the full `pytest -q` suite on the exact candidate commit.
- Preserve G412 tests for successful exact-entitlement reconciliation.
- If tests cannot run, do not delete the helper or rewrite tests.
- Keep this change isolated from G413's separately approved cleanup and all payment behavior changes.

## 7. Explicit non-actions

This audit changes no application code or tests. It creates no DDL, migrations, database/Neon access, PostgreSQL adapter, role, grant, credential, service, API, worker, payment flag, refund, subscription or entitlement behavior. No tests were run. No merge, PR update, release or deployment is included.

## 8. Owner decision requested

Choose one:
- **H-LEGACY-INBOX-FINALIZER-CLEANUP** — approve the narrow cleanup in section 5, gated on successful focused and full test runs;
- **KEEP** — retain the helper and repair the tests to supply valid exact entitlement evidence;
- **OTHER** — request a different scope.

Current status: **AWAITING OWNER DECISION.**
