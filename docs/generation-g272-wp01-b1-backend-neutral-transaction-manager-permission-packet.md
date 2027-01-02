# G272 — WP01-B1 Backend-Neutral Transaction Manager: Exact Permission Packet

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: owner permission request; documentation-only; no implementation performed.

## 1. Decision requested

Approve or reject one narrow source-only package:

**WP01-B1: implement backend-neutral transaction orchestration for the already-defined payment/readiness UoW contracts.**

Recommended decision: APPROVE WP01-B1 exactly as scoped below.

This is not approval for SQLite/PostgreSQL adapters, authorization-fence persistence, ExternalOperation SQL persistence, schema, runtime wiring, tests, compile, database access or production changes.

## 2. Why the work is split

The existing `storage.get_db()` opens and closes its own SQLite/PostgreSQL connection. Existing legacy storage functions also own commits. Wrapping those helpers inside a new UoW would risk nested connections and independently committed partial state.

Therefore WP01-B1 must not call or wrap legacy storage helpers. It defines only the backend-neutral transaction lifecycle/orchestration seam. Concrete backend sessions and repositories remain later, separately approved work.

## 3. Exact current source baseline

Current branch files were fetched before preparing this packet:

| File | Current blob SHA | Role |
|---|---|---|
| `transaction_uow.py` | `7f9e719ea0fbeb0f09560e136eb6cc6644f06432` | Purpose-bound UoW and capability Protocols, including WP01-A fence contract |
| `user_authorization_fence.py` | `c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a` | Pure immutable fence model; no persistence |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | Legacy connection context; selected backend; legacy storage commits |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` | Backend-neutral persistence Protocols |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | Coordinator with caller-owned `*_in` methods |

The branch has moved beyond the G269 planning baseline. These fingerprints are review anchors only. Before any authorized edit, re-fetch the exact files and verify their current SHAs. If either approved source file has materially changed, stop and return with a revised packet.

## 4. Exact files in scope

1. New file: `transaction_manager.py`
2. Existing file: `transaction_uow.py`

No other file may be edited.

## 5. Exact changes permitted

### 5.1 New transaction_manager.py

Implement a backend-neutral manager class (proposed name: `DefaultTransactionManager`) that satisfies the existing `TransactionManager` Protocol for the currently declared surfaces only:

- `payment_unit_of_work(*, purpose)` returning the existing `FencedPaymentComposedUnitOfWork`;
- `readiness_unit_of_work()` returning the existing read-only `ReadinessComposedUnitOfWork`.

The manager may depend only on an injected backend-session factory/Protocol. It must not import SQLite/PostgreSQL drivers, inspect environment variables, read connection strings, open files, call network/provider/Telegram APIs, or select a production backend.

The backend-session contract must be narrow and purpose-bound. It may expose only:
- explicit transaction begin with the requested read/write mode;
- retrieval of the already-authorized capability composition for the exact purpose;
- commit;
- rollback;
- close.

The physical connection remains private to the backend session. Neither the manager nor a handler receives a raw connection.

Lifecycle rules:
1. Validate purpose and read/write mode before opening a backend session.
2. Open exactly one session for one UoW.
3. Begin exactly one transaction.
4. Expose only the exact payment-fenced or read-only readiness capability composition.
5. On clean context exit, commit exactly once.
6. On any exception or cancellation, rollback exactly once and re-raise.
7. Close the session on every path, including begin/commit/rollback failures.
8. Never retry commit, rollback or provider effects automatically.
9. Never call a legacy storage helper or create a nested UoW.
10. Never perform network I/O, DDL, migration or schema discovery.
11. Do not silently convert READINESS into a write-capable transaction.
12. Reject invalid purpose/capability combinations before opening the session.

If correct close/rollback behavior cannot be implemented without relying on undocumented backend semantics, stop and return for owner review rather than guessing.

### 5.2 transaction_uow.py

Only the minimum backend-neutral Protocol additions needed by `transaction_manager.py` are permitted.

The existing public purpose names and payment/readiness capability surfaces must remain compatible. The existing fence-first payment contract must not be weakened. READINESS must remain read-only and must not expose fence mutation.

Do not add AI, reminder, product/task, G34 lifecycle or general-purpose raw-connection capabilities in this package. Do not expand the payment purpose whitelist.

## 6. Explicitly excluded files and work

Not authorized:
- `storage.py`, `commercial_storage.py`, `main.py`, handlers, workers or any caller;
- SQLite/PostgreSQL adapters or repositories;
- `user_authorization_fence.py` persistence changes;
- ExternalOperation SQL persistence, schema or aliases/audit/outbox tables;
- migrations, DDL, indexes, backfills or schema version changes;
- any new or modified tests;
- compile, lint, test execution or runtime startup;
- database/Neon access or branch operations;
- GitHub Actions;
- Telegram/provider API calls;
- production environment, restart or deployment;
- merge, PR retarget/close, or workflow changes.

WP01-B1 must not claim that a working database transaction backend exists. It will only establish a backend-neutral orchestration seam.

## 7. Acceptance criteria for static source review

- Only the two exact files in Section 4 are changed.
- Manager validates purpose before asking the backend to open a session.
- Exactly one session and one explicit transaction are used per UoW.
- Success path commits once and closes once.
- Exception/cancellation path rolls back once, re-raises, and closes once.
- Begin/commit/rollback failures do not cause duplicate commit/rollback attempts.
- No raw connection is exposed.
- No nested UoW or legacy helper is called.
- Payment UoW remains fence-first by contract and retains only approved payment capabilities.
- READINESS remains strictly read-only.
- No driver, environment, SQL, DDL, migration, network or provider dependency is introduced.
- Static review does not count as executable verification; tests and compile remain unperformed unless separately approved.

## 8. Dependencies and unresolved blockers

1. WP01-A pure model/Protocol work is complete, but has no concrete persistence implementation.
2. WP01-B1 alone cannot provide durable cross-process locking or real transaction behavior; backend sessions are still absent.
3. WP01-C SQLite adapter, WP01-D PostgreSQL adapter, WP01-E fence persistence and WP01-F ExternalOperation persistence require separate scopes and approvals.
4. G34-O1..O5 remain unapproved; do not introduce lifecycle capabilities.
5. D-01/D-02/D-08/D-09 and O-113 legal/retention decisions remain open and constrain schema, key management and migration.
6. Detailed O203-06 quota semantics remain unresolved.
7. Global lock order is not yet proven. O246-01..05 do not replace the required resource-graph proof and two-session concurrency evidence.
8. No compile or test permission is included in this request.
9. GitHub Actions remain unavailable under the recorded quota restriction until the reset date, and are not requested here.

## 9. Separate approvals still required after WP01-B1

Even if WP01-B1 is approved and implemented, separate exact owner decisions will still be required for:
- test authoring;
- local compile/lint;
- isolated SQLite adapter and tests;
- isolated PostgreSQL adapter and test-branch schema/tests;
- durable authorization-fence persistence and provisioning/backfill;
- ExternalOperation persistence adapters and schema;
- runtime composition and each caller migration;
- G34 lifecycle capabilities;
- any Actions, production, deployment or provider operations.

## 10. Non-actions

Creating G272 is documentation-only. No source or test files were changed or authored; no compile/tests were run; no schema, DDL, migration, database/Neon, Telegram/provider, Actions, production, deployment, merge or PR workflow operation was performed.

**Owner response required:** approve or reject WP01-B1 exactly as specified. A general “continue” is not treated as source, test, compile, adapter, database or runtime permission.
