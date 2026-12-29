# G415 — G412/G414 test-gate execution runbook

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: `28ef67bc889368da3f160b9dc4c37dec2e346595`
Status: TEST EXECUTION PLAN ONLY — NO TESTS EXECUTED; NO CODE OR TEST FILES CHANGED.

## 1. Purpose

Prepare a repeatable, commit-specific execution sequence for the mandatory G413/G414 cleanup gates. This document does not satisfy any test gate and does not authorize removal or rewriting of the legacy helpers/tests.

## 2. Exact focused test selection

Source inspection of the current branch confirms 17 G412 reconciliation tests in `tests/test_payment_confirmation_service.py`. The selection expression is:

```bash
python -m pytest -q tests/test_payment_confirmation_service.py -k reconciliation
```

Source inspection confirms exactly three G412 admin-handler tests in `tests/test_commercial_handlers.py`. Their names all begin with `test_payment_event_reconcile_command_`. The selection expression is:

```bash
python -m pytest -q tests/test_commercial_handlers.py -k payment_event_reconcile_command
```

The full suite command is:

```bash
python -m pytest -q
```

The focused commands must report 17 and 3 collected tests respectively. If the count differs, stop and inspect collection; do not treat a partial selection as satisfying the gate.

## 3. Required execution order

1. Fetch and record the exact active branch HEAD.
2. Run the 17-test G412 focused selection.
3. Run the 3-test G412 handler selection.
4. Run the complete test suite.
5. Record interpreter version, dependency installation result, exact commit SHA, exact commands, collected/passed/failed/skipped counts and full failure output.
6. Only if every gate passes on the same exact candidate commit may the approved G414 cleanup be prepared. Re-fetch the branch head before writing and pin the expected parent SHA.
7. After any code/test change, the candidate SHA changes. The full focused and full-suite gate must be rerun on that new exact candidate before the cleanup is considered verified.

No static source review, test collection, stale workflow run, or run from a different SHA substitutes for execution.

## 4. GitHub Actions workflow facts

The repository workflow is `.github/workflows/tests.yml`. It is manually triggered via `workflow_dispatch`, checks out the selected branch, installs `requirements.txt`, runs `pytest -q`, and conditionally runs PostgreSQL integration tests only when `POSTGRES_TEST_DATABASE_URL` is configured.

The workflow does not currently define a focused-test-only job. Therefore a successful manual workflow run can provide the full-suite gate, while focused results must be obtained from the logs only if separate focused commands are added in an independently approved workflow change or run in a trusted local environment.

No workflow-dispatch action is available in the connected GitHub toolset in this session. No workflow was started by this runbook.

## 5. Current availability and blockers

- The G412 focused tests and handler tests remain authored but unexecuted.
- At the time of this document, the known GitHub Actions quota restoration date is 2027-01-01. This was previously reported from repository/account context and has not been independently rechecked here.
- No local repository checkout or runnable Python environment for this repository is available in this work session.
- A push-triggered workflow run for this documentation commit was checked and none was returned. The workflow is manual-only.
- No test result is claimed.

## 6. Cleanup gates remain unchanged

G414-A owner approval permits only the narrow helper removal and test corrections already recorded. It remains conditional on all three successful test gates on the exact candidate SHA. Until then:
- preserve `commercial_storage.mark_telegram_payment_event_processed`;
- preserve the two existing tests unchanged;
- do not change payment or entitlement behavior;
- do not run database/Neon operations;
- do not merge, deploy, or enable payments.

## 7. Explicit non-actions

No pytest command, workflow, SQL, database, Neon, Telegram, production configuration, payment operation, PR, merge or deployment was executed.
