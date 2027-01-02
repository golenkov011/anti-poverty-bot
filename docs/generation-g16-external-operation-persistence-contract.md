# G16 — external-operation persistence contracts

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: backend-neutral contract + validated immutable DTOs; adapters and schema are not implemented.

## 1. Added files

- `external_operation_repository.py` — `ExternalOperationRepository` / `ExternalOperationUnitOfWork` protocols, lease/audit/outbox DTOs and bounded scan validation.
- `tests/test_external_operation_repository.py` — 9 pure validation tests.
- This document — transaction, lock, idempotency and adapter acceptance contract.

No database driver, SQL, DDL, migration, network, Telegram, provider, or filesystem dependency was added.

## 2. Transactional boundary

One caller-owned Unit of Work must atomically persist:
- operation insert + creation audit;
- operation claim + claim audit;
- every status CAS + corresponding audit event;
- expired lease → UNKNOWN + audit;
- verified reconciliation transition + audit;
- business completion + notification outbox insertion.

If any member fails, the whole transaction rolls back. The UoW commits only on clean context-manager exit. No method commits independently and no method performs network I/O. Audit is append-only; duplicate event ID with identical content is idempotent, different content conflicts.

The protocol requires the audit event as a mandatory argument to every state-changing method so callers cannot accidentally omit it. The adapter must additionally validate operation_id/domain/prior_status/resulting_status consistency.

## 3. Claim and fencing contract

Claim is one short write transaction:
1. lock the per-user lifecycle mutex for PRODUCT operations (and the separate payment mutex for PAYMENT operations);
2. lock the operation row;
3. validate exact immutable identity, due time, state and generation fence;
4. claim only PREPARED or due RETRYABLE_FAILURE;
5. assign a fresh lease_token, increment fencing_version and attempt_count;
6. persist owner reference and expiry;
7. append claim audit;
8. commit.

For PRODUCT operations, generation state/context must be checked while holding the same lifecycle serialization boundary used by close/revoke. PAYMENT operations are not assigned a product generation; they use the independent payment lock and exact payment identity. OPERATIONAL work has an explicit scope policy. Never hold either DB lock across HTTP.

Expired CLAIMED/RUNNING external work becomes UNKNOWN. A stale worker cannot finalize after a newer fencing version. UNKNOWN and NEEDS_REVIEW are excluded from normal due scans; they require reconciliation/operator review.

## 4. Idempotency and immutable identity

- operation_id is unique and stable for one logical action.
- Re-insert with same immutable envelope/fingerprint returns existing record; mismatch is conflict and audit.
- lease_token changes on every claim; fencing_version strictly increases.
- event_id is unique; event content cannot be overwritten.
- notification uniqueness is `(operation_id, notification_kind)`.
- due/unresolved scans are bounded to 1–500 rows, deterministic and cursor/age safe.
- repository never invents provider idempotency support. Provider-specific guarantees must be documented by the adapter.

## 5. Audit and privacy

Audit and outbox DTOs contain no raw Telegram user ID, charge ID, invoice payload, prompt, financial answer, token, or secret. References are opaque 64-character digests at the DTO boundary. For low-entropy identifiers (Telegram user IDs, charge IDs), adapters must use versioned HMAC-SHA-256 or random opaque references—not an unsalted public SHA-256 digest. Key custody/rotation remains owner decision D-02.

Notification stores a template key and opaque recipient reference only. Delivery state is independent of business operation state; delivered and delivery_unknown are mutually exclusive. Outbox delivery occurs outside transaction and must not re-run the business operation.

## 6. Lock ordering

For PRODUCT operation:
`user lifecycle mutex → generation row → operation row → product rows → audit/outbox rows`.

For PAYMENT operation:
`payment user lock → exact payment/chain rows → operation/audit/outbox rows`.

No transaction may acquire payment lock after generation lock or vice versa. Cross-domain account deletion handoff is an explicit saga step: resolve external recurring cancellation and exact local payment sync before product-data deletion. Generation close must never hold a generation DB lock during Telegram API.

## 7. Adapter acceptance

SQLite and PostgreSQL adapters must provide the same observable semantics:
- SQLite: explicit connection factory, no-create URI, write UoW begins `BEGIN IMMEDIATE` before lifecycle state read.
- PostgreSQL: injected psycopg 3 connection factory, READ COMMITTED, persistent per-user mutex row, explicit row locks and exact CAS rowcounts.
- both: composite ownership FK, unique unresolved operation constraint, unique operation/event/notification keys, immutable identity enforcement, append-only audit API, bounded scans.
- schema readiness is read-only and never creates/migrates tables.
- no implicit DSN/env lookup and no fallback to production database.

## 8. Required adapter and service tests

1. duplicate operation insert same identity vs mismatched fingerprint;
2. operation insert rolls back if audit insert fails;
3. concurrent claim exactly one lease wins;
4. claim and audit commit atomically;
5. stale token/fencing version cannot transition;
6. expired external lease becomes UNKNOWN with audit;
7. unknown excluded from due queue;
8. verified reconciliation + audit atomic;
9. operation completion + outbox insert atomic;
10. unique notification per operation/kind;
11. notification timeout does not reopen business operation;
12. product claim racing with generation close;
13. payment claim uses payment lock and no generation_id;
14. no network call occurs inside UoW;
15. SQLite/PostgreSQL contract parity;
16. real PostgreSQL independent-connection concurrency and crash injection.

Pure DTO tests do not prove transaction or concurrency semantics. Fake repositories are insufficient for DB lock proofs.

## 9. Remaining gaps and gates

- No SQLite/PostgreSQL adapter, DDL, migration, journal worker, reconciliation worker or notification sender exists yet.
- Existing app handlers/workers do not use these contracts.
- D-01/D-02/D-03/D-04/D-05/D-06/D-07/D-08/D-09/D-10 owner decisions remain open as documented in G9.
- Runtime tests and GitHub Actions were not run. No DB, Neon, Infrlo, production, Telegram/AI API, secrets, deployment or payment settings were touched.

## 10. Next implementation slice

G17: pure service/coordinator layer that accepts injected UoW/repository and a clock/ID factory; enforces domain transitions, audit consistency, exact PRODUCT context fence, payment separation, and no external I/O inside transaction. Then implement SQLite adapter only against an explicitly supplied isolated test DB after test permission/identity gates; PostgreSQL parity follows before any production activation.
