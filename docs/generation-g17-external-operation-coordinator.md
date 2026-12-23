# G17 — external-operation coordinator

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: pure application coordinator + contract tests; no adapter or runtime integration.

## 1. Added implementation

- `external_operation_coordinator.py` — injected repository, aware clock, ID factory and lease duration; prepare, claim, mark-running, finish, expire-lease and reconcile orchestration.
- `tests/test_external_operation_coordinator.py` — 9 pure boundary tests.
- `external_operation_repository.py` — extended with explicit product lifecycle and independent payment lock contracts; product lock can allow CLOSING only by explicit close-saga flag.

## 2. Scope fencing

- PRODUCT operations require immutable `UserDataContext`; envelope user/generation must match before persistence.
- PRODUCT UoW acquires lifecycle lock and validates exact persisted generation state. Default is ACTIVE; close saga must explicitly request `allow_closing=True`.
- PAYMENT operations reject product context and acquire only the independent payment mutex.
- Scoped OPERATIONAL operations require matching immutable context and lifecycle lock.
- Global OPERATIONAL operations reject a supplied product context and do not acquire a user generation lock.
- All operation transitions reacquire the appropriate scope lock inside the same write UoW.

The adapter must implement the lifecycle state check while holding the same mutex used by generation close/revoke. The boolean does not itself authorize a caller: only the close-saga service may pass it after validating the exact operation type and policy.

## 3. Transaction and side-effect boundaries

Coordinator methods only use repository UoWs and pure domain functions. They do not call Telegram, AI, HTTP, filesystem or provider APIs. Each state change supplies a corresponding audit event to the repository method; the adapter must write it atomically with the operation mutation. Claim returns a lease token and monotonically increasing fencing version. Expired external work becomes UNKNOWN. Reconciliation requires an explicit verified-evidence flag and opaque evidence digest; evidence verification itself belongs to the provider-specific reconciliation service, not this generic coordinator.

## 4. Important integration contract

Workers must:
1. create/prepare operation and commit;
2. claim and commit;
3. mark RUNNING and commit durable intent;
4. perform exactly one external action outside transaction;
5. finish as SUCCEEDED / RETRYABLE_FAILURE / UNKNOWN / NEEDS_REVIEW under the exact lease;
6. reconcile UNKNOWN from authoritative provider evidence, never by blind retry.

No worker may call provider APIs while a UoW is open. The coordinator is not yet wired to bot handlers, AI or reminder workers.

## 5. Remaining gaps

- No concrete SQLite/PostgreSQL adapters, DDL, migrations, journal worker, provider-specific reconciler or outbox sender.
- No real DB concurrency, transaction rollback, crash-window or provider integration evidence.
- D-01–D-10 owner decisions remain open.
- Runtime tests and GitHub Actions were not run; production, Neon, Infrlo, Telegram/AI, secrets, deployments and payment settings were not touched.
- The coordinator's contract tests are synthetic and do not prove DB locking, transaction atomicity or concurrency.

## 6. Next slice

G18: static integration design for AI request lifecycle and reminder send lifecycle. Map exact caller context, durable operation identity, provider request boundary, pre/post-send fences and reconciliation behavior. No provider calls or worker integration until persistence adapters and owner decisions are ready.
