# G17 — external-operation coordinator

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: pure application coordinator + contract tests; no adapter or runtime integration.

## Implementation
- `external_operation_coordinator.py`: injected repository, aware clock, ID factory and lease duration; prepare, claim, mark-running, finish, expire-lease and reconcile.
- `tests/test_external_operation_coordinator.py`: 9 pure boundary tests.
- `external_operation_repository.py`: explicit product lifecycle and independent payment lock contracts; CLOSING may be allowed only by explicit close-saga flag.

## Scope fencing
- PRODUCT requires immutable `UserDataContext`; envelope user/generation must match before persistence.
- PRODUCT UoW acquires lifecycle lock and validates exact persisted generation state. Default is ACTIVE; close saga must explicitly request `allow_closing=True`.
- PAYMENT rejects product context and acquires only the independent payment mutex.
- Scoped OPERATIONAL requires matching immutable context and lifecycle lock.
- Global OPERATIONAL rejects product context and does not acquire a user generation lock.
- Every transition reacquires its scope lock inside the same write UoW.

The adapter must validate generation state while holding the same mutex used by generation close/revoke. The boolean does not itself authorize a caller: only the close-saga service may pass it after validating exact operation type and policy.

## Transaction and side-effect boundaries
Coordinator methods use repository UoWs and pure domain functions only. They do not call Telegram, AI, HTTP, filesystem or provider APIs. Each state change supplies a corresponding audit event; adapter must persist it atomically with the operation mutation. Claim returns lease token and monotonically increasing fencing version. Expired external work becomes UNKNOWN. Reconciliation requires explicit verified-evidence flag and opaque evidence digest; evidence verification belongs to provider-specific reconciliation service.

## Remaining gaps
No concrete SQLite/PostgreSQL adapters, DDL, migrations, journal worker, provider-specific reconciler or outbox sender. No real DB concurrency, transaction rollback, crash-window or provider integration evidence. D-01–D-10 remain open. Runtime tests and GitHub Actions were not run; production, Neon, Infrlo, Telegram/AI, secrets, deployments and payment settings were not touched. Contract tests are synthetic and do not prove DB locking or atomicity.

## Next slice
G18: static integration design for AI request lifecycle and reminder send lifecycle. Map exact caller context, durable operation identity, provider request boundary, pre/post-send fences and reconciliation behavior. No provider calls or worker integration until persistence adapters and owner decisions are ready.
