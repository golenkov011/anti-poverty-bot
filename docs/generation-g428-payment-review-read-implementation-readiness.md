# G428 — implementation readiness and adversarial contract review

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 80fed45db2852b58be47fe725e9d8b630e6eaa67
Status: source audit and implementation gate; no application changes.

## 1. Audit conclusion

The G427 design is implementable with the existing transaction architecture and does not require a new table. The SQLite session already has the most important primitive: for read-only sessions it enables and verifies `PRAGMA query_only = ON` before issuing `BEGIN`. Existing tests already verify that a write attempt fails in a readiness transaction.

The implementation should reuse the existing transaction lifecycle and one-shot capability construction. It should not create a second transaction framework or a new connection abstraction.

## 2. Existing source facts verified on the active branch

Branch HEAD at audit start: `80fed45db2852b58be47fe725e9d8b630e6eaa67`.

- `transaction_manager.py`: `DefaultTransactionManager._unit_of_work(read_only=...)` owns begin, commit, rollback and close. `readiness_unit_of_work()` is the current read-only route and builds one capability.
- `transaction_uow.py`: `TransactionPurpose.READINESS`, `ReadinessQueryCapability`, `ReadinessComposedUnitOfWork`, `TransactionBackendSession` and `TransactionManager` are the current contracts.
- `sqlite_transaction_session.py`: read-only begin turns on and verifies `PRAGMA query_only` before `BEGIN`; capability construction requires an active read-only session and can happen only once.
- `postgres_transaction_session.py`: it issues `BEGIN READ ONLY` for read-only transactions; the new payment-review capability is not implemented.
- `sqlite_payment_capabilities.py`: `sqlite_capability_builder()` dispatches exact `TransactionPurpose` values and currently returns a readiness capability only for `READINESS`.
- `payment_entitlement_evidence.py`: `verify_existing_paid_entitlement()` accepts the caller's connection-bound execute function, performs no writes, and returns VERIFIED / NOT_VERIFIED / CONFLICT.
- `tests/test_sqlite_transaction_session.py`: current readiness tests already prove `query_only=1`, reject DDL, enforce one-shot capability construction, and verify transaction cleanup.
- `tests/test_transaction_uow_contracts.py`: current purpose validation and structural read-only capability tests provide the closest contract-test pattern.

The exact inspected file SHAs are recorded by the GitHub source history; no source files were modified in this audit.

## 3. Adversarial findings against G427

### Finding A — service actor parameter does not authenticate

G427 proposed `admin_user_id` and only required it to be a positive integer. That check does not establish that the caller is an authorized administrator. A positive non-admin ID would satisfy it.

Correction:
- The Telegram handler must check `ADMIN_TELEGRAM_ID` before invoking the service.
- If the service accepts an actor ID, it must compare it to the configured administrator ID, not merely validate positivity.
- Prefer the smallest design: keep authorization at the handler boundary and do not pass an unused actor ID into a read-only service. If audit attribution is later required, add an explicit, independently verified actor contract rather than a decorative integer parameter.

### Finding B — read-only purpose validation must be explicit

Current `validate_transaction_request()` blocks writes for READINESS and blocks read-only requests for several write purposes, but it is not a general allow-list of read-only purposes.

Correction:
- Add `PAYMENT_REVIEW_READ` as a named purpose.
- Explicitly reject `write=True` for it before the session factory is invoked.
- Keep payment write UoWs restricted to the existing explicit write-purpose allow-list.
- Do not use the generic payment UoW for this purpose.

### Finding C — do not duplicate the existing read-only enforcement

SQLite already sets `PRAGMA query_only=ON` before `BEGIN`, and the session prevents a second capability from being built. Reimplementing either behavior in the new capability would add no safety.

Correction:
- Reuse the current session lifecycle.
- Add a dedicated session builder method that checks active + read-only + not-yet-built.
- Keep the capability connection-private; expose only typed read methods.

### Finding D — preserve one-snapshot evidence verification

The canonical entitlement verifier is designed to use the caller's execute function. It must receive the execute method bound to the exact same connection as all other dossier reads. Do not call legacy `get_db()` helpers from the service.

Correction:
- The SQLite capability owns all exact-charge reads and calls `verify_existing_paid_entitlement(connection.execute, ...)`.
- The initial event/review owner lookup, fence read, subsequent event/review reread, payment/intent/subscription/chain/operation reads and verifier must all occur in the same read-only transaction.
- No second connection or helper that silently opens one is permitted.

## 4. Minimal implementation file set

Expected source files:
1. `transaction_uow.py`: purpose, typed snapshot/status contracts, narrow read capability and composed UoW protocols, manager/session protocol methods.
2. `transaction_manager.py`: one `payment_review_read_unit_of_work()`, using `read_only=True`.
3. `sqlite_transaction_session.py`: one active/read-only/one-shot capability builder method.
4. `sqlite_payment_capabilities.py`: dedicated SQLite read-only capability and one purpose dispatch branch; no write methods.
5. Focused tests:
   - `tests/test_transaction_uow_contracts.py`
   - `tests/test_sqlite_transaction_session.py`
   - a new focused payment-review read capability test module, unless an existing test module is a better fit after full tree inspection.
6. Later, separate service/handler/formatter files only after the data capability and its tests are verified.

Do not modify `commercial_storage.py` to compose independent legacy getters. Do not widen `ReadinessQueryCapability`.

## 5. TDD execution gate and current blocker

The repository's test command is `python -m pytest`; the workflow uses `pytest -q`. Required sequence:
1. Write tests for purpose validation, manager no-session rejection, session one-shot/read-only checks and non-mutation.
2. Run focused tests and observe the expected RED failures on the exact candidate commit.
3. Implement the smallest SQLite slice.
4. Run focused tests and observe GREEN.
5. Add dossier query/evidence tests and run them.
6. Run full `pytest -q` on the same final candidate SHA.

Current environment constraints:
- No local repository checkout is available in this session; the GitHub connector can inspect and edit repository objects but cannot execute Python tests.
- The GitHub Actions workflow is manual-only and the connected GitHub tools currently expose no workflow-dispatch action.
- Actions minutes are exhausted until the expected reset on 2027-01-01.
- Therefore neither RED nor GREEN can currently be demonstrated. Writing application code now would violate the project's TDD gate and create unverified payment/security code.

No test files were changed and no tests were run in G428.

## 6. Safe next step

Until a test runner is available, continue source-only work that does not alter runtime behavior: refine the typed snapshot fields against the exact table definitions and operation correlation rules, then prepare a focused test matrix. Do not implement the SQLite capability or handler before a real RED run is possible.

After test execution becomes available, implement the capability in one vertical slice, beginning with purpose validation and the session/manager wiring. Keep PostgreSQL fail-closed.

## 7. Explicit non-actions

No application source, tests, SQL, DDL, migrations, production DB, Neon project, Telegram provider, runtime backend, payment configuration, CI workflow, PR, merge or deployment was changed or executed.
