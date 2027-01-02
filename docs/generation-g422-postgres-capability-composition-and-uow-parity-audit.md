# G422 — PostgreSQL capability composition and UoW parity audit

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 24f1f430e37bb7bd106872e420c2044568c73e7e
Scope: source-only audit of the backend-neutral UoW manager, PostgreSQL session/factory, SQLite composition and PostgreSQL test coverage. No application code, SQL, database, Neon, runtime configuration, tests, PR, merge or deployment changed.

## 1. Executive result

The G421 session correction is present in the current branch. The PostgreSQL session now has the expected one-shot capability-build guard and no `_mark_built` calls.

The next boundary is still absent: the repository has no PostgreSQL capability builder/composition function and no PostgreSQL domain adapters. `PostgresTransactionSessionFactory` accepts a caller-supplied builder, but the inspected tree contains only `sqlite_capability_builder` and `create_sqlite_transaction_manager` as concrete composition.

**Verdict: PostgreSQL UoW composition remains incomplete; SQLite remains the only approved runtime path.**

## 2. Source snapshot

| File | Blob SHA | Finding |
|---|---|---|
| `postgres_transaction_session.py` | `2e4774c38e46737d5d90f8c47c8ffd0114cbea2c` | Private psycopg session and injected builder; no domain adapter implementation. |
| `tests/test_postgres_transaction_session.py` | `347d7219618fdeb1f51d91289a6dad66802b134e` | Fake-driver lifecycle tests; two tests cover the G421 regression. |
| `transaction_manager.py` | `718450e018c65499245fdd8e4fc0ca99416ded4f` | Typed composition for all purpose-bound UoWs. |
| `transaction_uow.py` | `cce0690adc6fdd416a5c4a5b8d7cf8d11d25e586` | Backend-neutral protocols and complete capability-set contracts. |
| `sqlite_payment_capabilities.py` | `58c1e5224fa68beb62ab39153210a60fdd4d60db` | Concrete SQLite builder and adapters. |
| `sqlite_transaction_session.py` | `4af39805fa06fef702463376f2755a6b3fadbb6f` | SQLite session implementing the backend session contract. |
| `tests/test_postgres_integration.py` | `dbb4d4f62d79d34f888fd705684015964420fd06` | Opt-in legacy storage integration tests, not new UoW parity tests. |

## 3. Purpose-by-purpose parity matrix

| UoW purpose | Manager contract | PostgreSQL session entry point | PostgreSQL concrete builder/adapter |
|---|---|---|---|
| USER_DATA | 10-part `UserDataCapabilitySet` | `user_data_capabilities()` | Missing |
| PREPARE / CLAIM / FINALIZE / RECONCILE | fence + payment + intent + ExternalOperation + optional settlement | `payment_capabilities(purpose=...)` | Missing |
| REFUND | fence + payment + ExternalOperation + refund | `payment_refund_capabilities()` | Missing |
| INBOX_RECEIVE | receipt-only payment event capability | `payment_inbox_capability()` | Missing |
| SUBSCRIPTION_UPDATE_RECEIVE | receipt-only subscription update inbox | `subscription_update_inbox_capability()` | Missing |
| SUBSCRIPTION_UPDATE_APPLY | fence + payment + subscription update application | `subscription_update_application_capabilities()` | Missing |
| SUBSCRIPTION_CANCELLATION | fence + payment + ExternalOperation + cancellation + subscription update verifier | `payment_capabilities(purpose=SUBSCRIPTION_CANCELLATION)` | Missing |
| READINESS | read-only readiness query capability | `readiness_capability()` | Missing |

The session methods are dispatch points, not adapters. A valid-looking fake capability set in a unit test does not implement database behavior.

## 4. Important composition detail

`transaction_manager.py` does not accept a partial set for cancellation: it requires the cancellation and subscription-update application capabilities in addition to the fence, payment lock and ExternalOperation repository.

Likewise, refund composition requires all four members of `PaymentRefundCapabilitySet`; USER_DATA requires all ten members. The manager checks the runtime protocol contracts before exposing the composed UoW.

The SQLite builder demonstrates the intended pattern: it branches on the exact `TransactionPurpose`, creates a shared lock-order object for the transaction, and returns only the capability set allowed for that purpose. No equivalent PostgreSQL builder was found.

## 5. Test evidence boundary

`tests/test_postgres_transaction_session.py` uses a fake connection and injected fake builders. It verifies session lifecycle and type/one-shot guards, not SQL, row locking, isolation, schema constraints, atomic multi-table writes, concurrency or real PostgreSQL commit behavior.

`tests/test_postgres_integration.py` opts into a PostgreSQL URL but calls legacy `storage.init_db()` and `commercial_storage.init_commercial_db()`, then exercises legacy direct-storage functions. It does not construct the PostgreSQL capability sets required by the new UoW manager. It is not evidence of payment/refund/cancellation/User Data UoW parity.

No tests were run in this audit.

## 6. Implementation order

1. Preserve the current SQLite runtime and the G416 cleanup gate.
2. Keep migration/bootstrap/readiness work separate; do not use application startup as a migration runner.
3. Implement PostgreSQL Authorization Fence and transaction lock-order foundation.
4. Implement PostgreSQL ExternalOperation repository and identity aliases with the approved immutable audit semantics.
5. Implement payment-scope lock and payment intent/inbox/settlement/review capabilities.
6. Implement subscription-update inbox/application and cancellation capabilities.
7. Implement refund capability against the same fence, payment lock and ExternalOperation transaction boundary.
8. Implement all ten USER_DATA adapters, including lifecycle and diagnostic finalization.
9. Add real PostgreSQL 17 integration tests for each purpose, including concurrency, rollback, idempotency, exact ownership and commit-outcome-unknown behavior.
10. Add read-only readiness/catalog fingerprint implementation and validate against an explicitly approved disposable PostgreSQL 17 target.
11. Only after parity evidence and a separate review, consider wiring any service to PostgreSQL.

Do not create a partial builder that silently returns SQLite adapters, raw SQL escape hatches, permissive stubs, or capabilities with methods that are not implemented. Missing capability must fail closed.

## 7. Non-actions

- No application source or test files changed.
- No DDL, migrations, GRANTs, roles or database objects changed.
- No Neon or live PostgreSQL target contacted.
- No test or GitHub Actions run.
- No production backend/configuration changed.
- No PR, merge or deployment.
- No G416 test-gate bypass.

## 8. Verdict

The session layer is corrected at source level, but there is still no PostgreSQL application capability composition. The PostgreSQL path is not ready to serve payments, refunds, subscriptions or user data. Continue with adapter design and implementation in dependency order, keeping SQLite as the sole approved runtime until all parity gates pass.
