# G416 — G414 cleanup test-gate contradiction and owner decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Audited HEAD: `7997097eb0d25ae26a94b36400f08527d3271892`
Status: SOURCE-LEVEL GATE REVIEW ONLY — NO TESTS EXECUTED; NO CODE OR TEST FILES CHANGED.

## 1. Purpose

G414-A approved removal of the unused legacy helper `commercial_storage.mark_telegram_payment_event_processed` and correction of two tests, but made all 17 G412 focused tests, all 3 G412 handler tests, and the complete `pytest -q` suite mandatory before any helper or test deletion/rewrite.

A source-level review reveals that the complete pre-change suite includes two tests whose current expectations contradict the helper's exact-entitlement safety contract. This creates a likely circular test gate. This packet does not silently alter the existing owner approval.

## 2. Exact source evidence

The following two tests in `tests/test_commercial_storage.py` call the legacy helper with only a durable inbox receipt and no pre-existing paid payment, paid intent, active subscription or active subscription chain:

1. `test_telegram_payment_event_inbox_is_idempotent_and_tracks_review`
   - records a Telegram event;
   - moves it to `needs_review`;
   - confirms it appears in the pending queue;
   - calls `mark_telegram_payment_event_processed` twice and expects `True`;
   - then expects the event to disappear from the pending queue.

2. `test_unresolved_payment_activity_blocks_new_checkout_until_reconciled`
   - records a Telegram event;
   - confirms unresolved activity blocks checkout;
   - calls `mark_telegram_payment_event_processed` and expects `True`;
   - then expects unresolved activity to disappear, before creating a payment intent.

The G414 audit found that the helper calls `_has_exact_committed_payment_entitlement`, which delegates to the canonical verifier. That verifier requires coherent proof of an existing paid entitlement. An inbox receipt alone is not sufficient. Therefore the two tests' current positive expectations conflict with the helper's own stated safety contract.

This is a static conclusion from source inspection. No runtime failure or passing/failing pytest result is claimed.

## 3. Why the current gate is circular

The complete pre-change `pytest -q` suite includes both tests above. The approved cleanup explicitly requires rewriting those tests so that they no longer expect a receipt-only event to be marked processed. But G414-A prohibits those rewrites until the complete pre-change suite passes.

If the two tests fail as their source contracts indicate, the cleanup cannot reach the state required to make the suite pass. If they unexpectedly pass, that would need investigation before accepting the source-level contract mismatch.

The blocker is not a reason to weaken entitlement verification or to treat a Telegram receipt as proof of payment.

## 4. Recommended replacement gate sequence

Recommendation: preserve the same approved code scope, but replace only the ordering of the test gate as follows:

### Gate 1 — baseline safety tests before cleanup

On the exact current pre-change commit, run and require success for:

```bash
python -m pytest -q tests/test_payment_confirmation_service.py -k reconciliation
python -m pytest -q tests/test_commercial_handlers.py -k payment_event_reconcile_command
```

The first selection must collect 17 tests; the second must collect 3. Any count mismatch or failure stops the work.

Do not require the entire pre-change suite to pass if its known receipt-only legacy expectations are the blocker. Capture the full pre-change suite result as diagnostic evidence if it can be run, but do not use that result to authorize changes.

### Gate 2 — implement only the already approved G414 scope

After Gate 1 passes, and only after owner approval of this revised gate ordering:
- remove only `commercial_storage.mark_telegram_payment_event_processed`;
- remove its test import;
- rewrite the two named tests to verify receipt persistence, review transition, pending-queue behavior and redelivery idempotency without implying entitlement;
- preserve unresolved activity as a checkout blocker until exact payment evidence is reconciled;
- add a source-level assertion that production source has no references to the removed helper;
- retain the canonical verifier, `_has_exact_committed_payment_entitlement`, and all G412 fenced reconciliation code/tests.

No other payment behavior changes.

### Gate 3 — verify the exact cleanup candidate

On the exact resulting candidate commit, require:

```bash
python -m pytest -q tests/test_commercial_storage.py::test_telegram_payment_event_inbox_is_idempotent_and_tracks_review tests/test_commercial_storage.py::test_unresolved_payment_activity_blocks_new_checkout_until_reconciled
python -m pytest -q tests/test_payment_confirmation_service.py -k reconciliation
python -m pytest -q tests/test_commercial_handlers.py -k payment_event_reconcile_command
python -m pytest -q
```

All four commands must pass on the same candidate SHA. Any failure blocks further cleanup or release. Record Python version, dependency installation, SHA, collected/passed/failed/skipped counts and failure output.

This sequence ensures the safe replacement behavior is tested, while preserving the original 17+3 critical G412 protections and the full-suite gate on the actual cleanup candidate.

## 5. Options for owner decision

- **G416-REORDER** — approve only the revised gate sequence in section 4. All G414 code scope and non-actions remain unchanged.
- **KEEP-ORIGINAL-GATE** — do not change the existing G414-A test gate. Preserve helper and tests unchanged until the original gate can be satisfied.
- **OTHER** — provide a different gate sequence.

No code or test changes are authorized by this packet. Existing G414-A approval remains recorded but cannot be executed under the recommended revised sequence until the owner explicitly approves the gate adjustment.

## 6. Execution availability

The current GitHub workflow `.github/workflows/tests.yml` is manual-only (`workflow_dispatch`). It installs dependencies, runs the full `pytest -q`, and conditionally runs PostgreSQL integration tests when the dedicated secret is configured.

The connected GitHub integration available in this session exposes workflow-run reads and job-log reads but no workflow-dispatch action. No workflow was started. No local test run was possible in this session. The previously reported Actions quota restoration date was 2027-01-01; it has not been independently rechecked here.

## 7. Explicit non-actions

No pytest command or workflow was run. No application source or test file was modified. No SQL/DDL, database, Neon, Telegram, production configuration, payment, refund, subscription, PR, merge, release or deployment action was performed.
